({
  setup: function(config) {
    this.limits = JSON.parse(config);
    for (var name of ['maxSteps', 'maxWrites', 'maxSha3Operations',
                      'maxPreimageBytes', 'maxObservedStorage']) {
      if (!Number.isSafeInteger(this.limits[name]) || this.limits[name] < 0) {
        throw new Error('slotscan missing or invalid limit: ' + name);
      }
    }
  },
  writes: [], sha3s: [], frames: {}, frameStack: [],
  observedKeys: [], observedKeySet: {}, observedOverflow: false,
  pendingCompletions: {}, nextFrameId: 1,
  steps: 0, hookEnters: 0, hookExits: 0,
  lastOp: null, lastDepth: null, sha3Bytes: 0, fatal: null,
  isCall: function(type) {
    return type === 'CALL' || type === 'STATICCALL' ||
      type === 'DELEGATECALL' || type === 'CALLCODE';
  },
  isCreate: function(type) {
    return type === 'CREATE' || type === 'CREATE2';
  },
  wordHex: function(word) {
    var hex = word.toString(16);
    while (hex.length < 64) hex = '0' + hex;
    return '0x' + hex;
  },
  wordAddress: function(word) {
    var hex = word.toString(16);
    while (hex.length < 40) hex = '0' + hex;
    return '0x' + hex.slice(-40).toLowerCase();
  },
  rememberSload: function(address, slot) {
    var key = address + ':' + slot;
    if (this.observedKeySet[key]) return;
    if (this.observedKeys.length >= this.limits.maxObservedStorage) {
      this.observedOverflow = true;
      return;
    }
    this.observedKeySet[key] = true;
    this.observedKeys.push({address: address, slot: slot});
  },
  resolveCode: function(requestedHex, db) {
    // Frame identities are hex strings. The tracer DB takes buffers.
    var rawCode = toHex(db.getCode(toAddress(requestedHex)));
    if (rawCode.slice(0, 8) === '0xef0100') {
      if (rawCode.length === 48) {
        return {
          code: '0x' + rawCode.slice(8),
          attribution: 'exact',
          source: 'eip7702',
          designator: rawCode
        };
      }
      return {
        code: null,
        attribution: 'unknown',
        source: 'unknown',
        designator: null
      };
    }
    return {
      code: requestedHex,
      attribution: 'exact',
      source: 'direct',
      designator: null
    };
  },
  applyCodeResolution: function(frame, resolution) {
    frame.code_address = resolution.code;
    frame.code_attribution = resolution.attribution;
    frame.code_source = resolution.source;
    frame.code_designator = resolution.designator;
  },
  currentFrame: function() {
    if (this.frameStack.length === 0) {
      throw new Error('slotscan frame stack is empty');
    }
    return this.frames[this.frameStack[this.frameStack.length - 1]];
  },
  ensureRoot: function(log, db) {
    if (this.frameStack.length !== 0) return;
    var requested = toHex(log.contract.getAddress()).toLowerCase();
    var frame = {
      id: 0,
      parent_id: null,
      type: 'ROOT',
      depth: log.getDepth(),
      storage_address: requested,
      requested_code_address: requested,
      code_address: null,
      code_attribution: 'unknown',
      code_source: 'unknown',
      code_designator: null,
      target_confirmed: true,
      faulted: false,
      exit_error: null,
      outcome: 'open',
      completion_validated: true,
      completion_word: null,
      has_writes: false
    };
    this.applyCodeResolution(frame, this.resolveCode(requested, db));
    this.frames[0] = frame;
    this.frameStack.push(0);
  },
  confirmCurrentFrame: function(log, db) {
    var frame = this.currentFrame();
    if (frame.target_confirmed) return;
    var actualStorage = toHex(log.contract.getAddress()).toLowerCase();
    if (actualStorage !== frame.storage_address ||
        log.getDepth() !== frame.depth) {
      throw new Error('slotscan hook/step context mismatch');
    }
    this.applyCodeResolution(
      frame,
      this.resolveCode(frame.requested_code_address, db)
    );
    frame.target_confirmed = true;
  },
  consumeCompletion: function(log) {
    var parent = this.currentFrame();
    var completion = this.pendingCompletions[parent.id];
    if (!completion) return;
    if (log.stack.length() < 1) {
      throw new Error('slotscan child return word is missing');
    }
    var child = this.frames[completion.frame_id];
    var word = this.wordHex(log.stack.peek(0));
    var failed = false;
    if (this.isCall(child.type)) {
      if (word !== '0x' + '0'.repeat(64) &&
          word !== '0x' + '0'.repeat(63) + '1') {
        throw new Error('slotscan call return word is malformed');
      }
      failed = word === '0x' + '0'.repeat(64);
      var exitFailed = child.faulted || child.exit_error !== null;
      if (failed !== exitFailed) {
        throw new Error('slotscan call completion contradicts exit');
      }
    } else if (this.isCreate(child.type)) {
      failed = word === '0x' + '0'.repeat(64);
      if (!failed &&
          this.wordAddress(log.stack.peek(0)) !==
            child.requested_code_address) {
        throw new Error('slotscan creation return address mismatch');
      }
      if (!failed && (child.faulted || child.exit_error !== null)) {
        throw new Error('slotscan creation success contradicts exit');
      }
    } else {
      throw new Error('slotscan completion has unsupported frame type');
    }
    child.outcome = failed ? 'failed' : 'succeeded';
    child.completion_validated = true;
    child.completion_word = word;
    delete this.pendingCompletions[parent.id];
  },
  reachLimit: function(marker) {
    this.fatal = marker;
    throw new Error('slotscan trace limit exceeded: ' + marker);
  },
  rethrow: function(error) {
    if (this.fatal === null) this.fatal = 'tracer:exception';
    throw error;
  },
  onStep: function(log, db) {
    if (this.steps >= this.limits.maxSteps) this.reachLimit('limit:steps');
    this.ensureRoot(log, db);
    this.consumeCompletion(log);
    this.confirmCurrentFrame(log, db);
    var frame = this.currentFrame();
    var op = log.op.toString();
    this.lastOp = op;
    this.lastDepth = log.getDepth();
    if (op === 'SLOAD') {
      this.rememberSload(
        frame.storage_address,
        this.wordHex(log.stack.peek(0))
      );
    } else if (op === 'SSTORE' || op === 'TSTORE') {
      if (this.writes.length >= this.limits.maxWrites) {
        this.reachLimit('limit:writes');
      }
      frame.has_writes = true;
      this.writes.push({
        pc: log.getPC(),
        slot: this.wordHex(log.stack.peek(0)),
        value: this.wordHex(log.stack.peek(1)),
        old_value: null,
        opcode: op,
        namespace: op === 'SSTORE' ? 'persistent' : 'transient',
        depth: log.getDepth(),
        index: this.steps,
        frame_id: frame.id
      });
    } else if (op === 'SHA3' || op === 'KECCAK256') {
      var offset = parseInt(log.stack.peek(0).toString());
      var size = parseInt(log.stack.peek(1).toString());
      if (size >= 32 && size <= 256) {
        if (this.sha3s.length >= this.limits.maxSha3Operations) {
          this.reachLimit('limit:sha3');
        }
        if (this.sha3Bytes + size > this.limits.maxPreimageBytes) {
          this.reachLimit('limit:preimage_bytes');
        }
        this.sha3s.push({
          address: frame.storage_address,
          preimage: toHex(log.memory.slice(offset, offset + size)),
          size: size,
          depth: log.getDepth()
        });
        this.sha3Bytes += size;
      }
    }
    this.steps += 1;
  },
  onFault: function(log, db) {
    // Reth calls fault after step for the same failed opcode.
    // Counting it again shifts every later write index in that frame.
    this.ensureRoot(log, db);
    this.consumeCompletion(log);
    this.confirmCurrentFrame(log, db);
    var frame = this.currentFrame();
    frame.faulted = true;
    this.lastOp = log.op.toString();
    this.lastDepth = log.getDepth();
  },
  onEnter: function(call) {
    var parent = this.currentFrame();
    var type = call.getType().toString();
    if (!this.isCall(type) && !this.isCreate(type) &&
        type !== 'SELFDESTRUCT') {
      throw new Error('slotscan unsupported hook frame type');
    }
    var target = toHex(call.getTo()).toLowerCase();
    var storage = (
      type === 'DELEGATECALL' || type === 'CALLCODE'
    ) ? parent.storage_address : target;
    var id = this.nextFrameId++;
    this.frames[id] = {
      id: id,
      parent_id: parent.id,
      type: type,
      depth: parent.depth + 1,
      storage_address: storage,
      requested_code_address: target,
      code_address: null,
      code_attribution: 'unknown',
      code_source: 'unknown',
      code_designator: null,
      target_confirmed: false,
      faulted: false,
      exit_error: null,
      outcome: 'open',
      completion_validated: false,
      completion_word: null,
      has_writes: false
    };
    this.frameStack.push(id);
    this.hookEnters += 1;
  },
  onExit: function(result) {
    if (this.frameStack.length <= 1) {
      throw new Error('slotscan unmatched exit hook');
    }
    var child = this.currentFrame();
    var rawError = result.getError();
    child.exit_error = (
      typeof rawError === 'undefined' ? null : String(rawError)
    );
    child.outcome = (
      child.faulted || child.exit_error !== null
    ) ? 'failed' : 'succeeded';
    this.frameStack.pop();
    this.hookExits += 1;
    if (!child.has_writes) return;
    var parent = this.currentFrame();
    parent.has_writes = true;
    if (this.pendingCompletions[parent.id]) {
      throw new Error('slotscan parent has two pending completions');
    }
    this.pendingCompletions[parent.id] = {frame_id: child.id};
  },
  step: function(log, db) {
    try {
      this.onStep(log, db);
    } catch (error) {
      this.rethrow(error);
    }
  },
  fault: function(log, db) {
    try {
      this.onFault(log, db);
    } catch (error) {
      this.rethrow(error);
    }
  },
  enter: function(call) {
    try {
      this.onEnter(call);
    } catch (error) {
      this.rethrow(error);
    }
  },
  exit: function(result) {
    try {
      this.onExit(result);
    } catch (error) {
      this.rethrow(error);
    }
  },
  fatalResult: function() {
    return {
      fatal: this.fatal,
      stepCount: this.steps,
      hookEnters: this.hookEnters,
      hookExits: this.hookExits
    };
  },
  result: function(ctx, db) {
    if (this.fatal !== null) return this.fatalResult();
    var executable = this.frames[0] !== undefined;
    if (!executable) {
      if (this.steps !== 0 || this.hookEnters !== 0 ||
          this.hookExits !== 0 || this.writes.length !== 0 ||
          this.sha3s.length !== 0 || this.frameStack.length !== 0) {
        this.fatal = 'tracer:exception';
        return this.fatalResult();
      }
      return {
        fatal: null,
        executable: false,
        stepCount: 0,
        hookEnters: 0,
        hookExits: 0,
        frameStack: [],
        writes: [],
        sha3s: [],
        frames: [],
        observedStorage: {},
        observedStorageComplete: true,
        lastOp: null,
        lastDepth: null
      };
    }
    if (this.hookEnters !== this.hookExits ||
        this.frameStack.length !== 1 ||
        this.frameStack[0] !== 0) {
      this.fatal = 'tracer:exception';
      return this.fatalResult();
    }
    for (var pendingParent in this.pendingCompletions) {
      this.fatal = 'tracer:exception';
      return this.fatalResult();
    }
    var root = this.frames[0];
    root.exit_error = ctx.error ? String(ctx.error) : null;
    root.outcome = (
      root.faulted || root.exit_error !== null
    ) ? 'failed' : 'succeeded';
    var needed = {};
    for (var i = 0; i < this.writes.length; i++) {
      var current = this.writes[i].frame_id;
      while (current !== null && current !== undefined) {
        var evidenceFrame = this.frames[current];
        if (!evidenceFrame) {
          this.fatal = 'tracer:exception';
          return this.fatalResult();
        }
        needed[current] = true;
        current = evidenceFrame.parent_id;
      }
    }
    var outputFrames = [];
    for (var frameId in needed) {
      var frame = this.frames[frameId];
      if (!frame.target_confirmed || frame.outcome === 'open' ||
          (frame.id !== 0 && !frame.completion_validated)) {
        this.fatal = 'tracer:exception';
        return this.fatalResult();
      }
      outputFrames.push({
        id: frame.id,
        parent_id: frame.parent_id,
        type: frame.type,
        depth: frame.depth,
        storage_address: frame.storage_address,
        requested_code_address: frame.requested_code_address,
        code_address: frame.code_address,
        code_attribution: frame.code_attribution,
        code_source: frame.code_source,
        code_designator: frame.code_designator,
        target_confirmed: frame.target_confirmed,
        faulted: frame.faulted,
        exit_error: frame.exit_error,
        outcome: frame.outcome,
        completion_validated: frame.completion_validated,
        completion_word: frame.completion_word
      });
    }
    var observationKeys = [];
    var observationSet = {};
    var observedStorage = {};
    var observedStorageComplete = true;
    var hasPersistentWrites = false;
    var maxObserved = this.limits.maxObservedStorage;
    var addObservation = function(address, slot) {
      var key = address + ':' + slot;
      if (observationSet[key]) return;
      if (observationKeys.length >= maxObserved) {
        observedStorageComplete = false;
        return;
      }
      observationSet[key] = true;
      observationKeys.push({address: address, slot: slot});
    };
    for (var writeIndex = 0;
         writeIndex < this.writes.length;
         writeIndex++) {
      var write = this.writes[writeIndex];
      if (write.namespace !== 'persistent') continue;
      hasPersistentWrites = true;
      addObservation(
        this.frames[write.frame_id].storage_address,
        write.slot
      );
    }
    if (hasPersistentWrites) {
      if (this.observedOverflow) observedStorageComplete = false;
      for (var observedIndex = 0;
           observedIndex < this.observedKeys.length;
           observedIndex++) {
        var observedKey = this.observedKeys[observedIndex];
        addObservation(observedKey.address, observedKey.slot);
      }
      for (var stateIndex = 0;
           stateIndex < observationKeys.length;
           stateIndex++) {
        var stateKey = observationKeys[stateIndex];
        if (!observedStorage[stateKey.address]) {
          observedStorage[stateKey.address] = {};
        }
        try {
          observedStorage[stateKey.address][stateKey.slot] =
            toHex(db.getState(
              toAddress(stateKey.address),
              toWord(stateKey.slot)
            ));
        } catch (error) {
          observedStorage[stateKey.address][stateKey.slot] = null;
          observedStorageComplete = false;
        }
      }
    }
    return {
      fatal: null,
      executable: true,
      stepCount: this.steps,
      hookEnters: this.hookEnters,
      hookExits: this.hookExits,
      frameStack: this.frameStack,
      writes: this.writes,
      sha3s: this.sha3s,
      frames: outputFrames,
      observedStorage: observedStorage,
      observedStorageComplete: observedStorageComplete,
      lastOp: this.lastOp,
      lastDepth: this.lastDepth
    };
  }
})
