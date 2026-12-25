"""Convert raw storage words to typed values."""

from decimal import Context, Decimal
from typing import Any

from web3 import Web3

from app.models.domain import DecodedValue, StorageType, StorageWord
from app.services.storage_rules import scalar_type


def _word_bytes(value: str) -> bytes:
    return bytes.fromhex(value.removeprefix("0x")).rjust(32, b"\x00")


class TypeDecoder:
    """Decode raw storage words using their declared types."""

    def decode(
        self,
        raw_value: bytes,
        type_info: StorageType,
        offset: int = 0,
        size: int | None = None,
    ) -> DecodedValue:
        """Decode one value; ``offset`` counts bytes from the word's right edge."""
        raw_value = raw_value.rjust(32, b"\x00")
        size = min(32, size or type_info.num_bytes or 32)
        data = raw_value[max(0, 32 - offset - size) : 32 - offset]
        return DecodedValue(
            raw="0x" + raw_value.hex(),
            decoded=self._decode_scalar(data, type_info),
            type_label=type_info.label,
        )

    def decode_write(
        self,
        word: StorageWord | None,
        before: str | None,
        after: str | None,
    ) -> tuple[DecodedValue | None, DecodedValue | None]:
        """Decode both sides of a write the same way.

        A Solidity string that crosses 32 bytes stores its contents on one side
        and a length on the other, so the pair falls back to lengths together.
        """
        values = [_word_bytes(value) if value else None for value in (before, after)]
        if word and word.kind == "bytes" and self.holds_length(before, after):
            decoded = [
                self._uint_word(raw, self._dynamic_length(raw)) if raw else None
                for raw in values
            ]
        else:
            decoded = [self.decode_word(word, raw) if raw else None for raw in values]
        return decoded[0], decoded[1]

    def decode_word(
        self,
        word: StorageWord | None,
        raw_value: bytes,
    ) -> DecodedValue | None:
        if word is None or word.kind == "opaque":
            return self.decode_heuristic(raw_value)
        if word.kind == "value":
            item = word.fields[0]
            return self.decode(raw_value, item.type_info, item.offset, item.size)
        if word.kind == "packed":
            return DecodedValue(
                raw="0x" + raw_value.hex(),
                decoded={
                    item.name: self.decode(
                        raw_value, item.type_info, item.offset, item.size
                    ).decoded
                    for item in word.fields
                },
                type_label="packed",
            )
        if word.kind == "length":
            return self._uint_word(raw_value, int.from_bytes(raw_value, "big"))
        label = "string" if word.type_info.label.lower().startswith("string") else "bytes"
        if word.kind == "bytes_data":
            return self.decode_dynamic_bytes_data_slot(
                raw_value, label, word.data_index or 0
            )
        if word.kind == "bytes":
            try:
                return self.decode_dynamic_bytes_slot(raw_value, label)
            except ValueError:
                return None  # Not a header the compiler could have written.
        return None

    @staticmethod
    def holds_length(*values: str | None) -> bool:
        """Whether any Solidity string/bytes header points at separate data."""
        return any(int(value, 16) & 1 for value in values if value)

    @staticmethod
    def _dynamic_length(raw_value: bytes) -> int:
        header = int.from_bytes(raw_value, "big")
        return (header - 1) // 2 if header & 1 else raw_value[-1] // 2

    @staticmethod
    def _uint_word(raw_value: bytes, value: int) -> DecodedValue:
        return DecodedValue(
            raw="0x" + raw_value.hex(),
            decoded=value,
            type_label="uint256",
        )

    def _decode_scalar(self, data: bytes, type_info: StorageType) -> Any:
        kind, size = scalar_type(type_info.label) or (None, 0)
        if kind == "bool":
            return any(data)
        if kind == "uint":
            return int.from_bytes(data, "big")
        if kind == "int":
            return int.from_bytes(data, "big", signed=True)
        if kind == "bytesN":
            return "0x" + data[:size].hex()
        label = (type_info.label or "").lower()
        if label == "decimal":
            # Vyper decimals are signed fixed point with ten decimal places. The
            # default decimal context would round values beyond 28 digits.
            scaled = int.from_bytes(data, "big", signed=True)
            return format(Decimal(scaled).scaleb(-10, Context(prec=80)), "f")
        if (
            kind == "address"
            or type_info.kind == "contract"
            # Vyper interface types carry no marker beyond their name.
            or label.startswith(("erc", "ierc"))
            # User-defined value types name no underlying type, and a 20-byte
            # width is only ever an address.
            or (type_info.kind == "value" and type_info.num_bytes == 20)
        ):
            return Web3.to_checksum_address(data[-20:].rjust(20, b"\x00"))
        if type_info.kind == "struct" or label.startswith("struct"):
            return self.decode_heuristic(data).decoded
        if type_info.encoding == "bytes":
            text_label = "string" if label.startswith("string") else "bytes"
            return self.decode_dynamic_bytes_slot(data, text_label).decoded
        if type_info.encoding in {"inplace", "dynamic_array"}:
            return int.from_bytes(data, "big")
        return "0x" + data.hex()

    def decode_heuristic(self, raw_value: bytes) -> DecodedValue:
        """Describe a word whose type is unknown.

        A value only reads as an address when it needs more than 112 bits but
        no more than 160. Token amounts, timestamps, and counters fall below
        that range, so they stay numbers instead of posing as addresses, while
        vanity addresses with several leading zero bytes still qualify.
        """
        raw_value = raw_value.rjust(32, b"\x00")
        value = int.from_bytes(raw_value, "big")
        if 112 < value.bit_length() <= 160:
            return DecodedValue(
                raw="0x" + raw_value.hex(),
                decoded=Web3.to_checksum_address(raw_value[-20:]),
                type_label="address",
            )
        return self._uint_word(raw_value, value)

    def decode_dynamic_bytes_slot(
        self, raw_value: bytes, type_label: str = "string"
    ) -> DecodedValue:
        """
        Decode a single slot for a dynamic bytes/string variable.

        Solidity dynamic bytes storage:
        - Short (< 32 bytes): data stored inline, length*2 in last byte (even)
        - Long (>= 32 bytes): length*2+1 in slot (odd), data at keccak256(slot)
        """
        if len(raw_value) < 32:
            raw_value = raw_value.rjust(32, b"\x00")

        raw_hex = "0x" + raw_value.hex()
        length, is_inline = self.inspect_dynamic_bytes_slot(raw_value)

        if is_inline:
            # Short encoding: length*2 in last byte, data inline
            if length == 0:
                return DecodedValue(
                    raw=raw_hex,
                    decoded="",
                    type_label=type_label,
                )
            data = raw_value[:length]
            if type_label == "string":
                try:
                    decoded_str = data.decode("utf-8")
                    return DecodedValue(
                        raw=raw_hex,
                        decoded=decoded_str,
                        type_label=type_label,
                    )
                except UnicodeDecodeError:
                    return DecodedValue(
                        raw=raw_hex,
                        decoded="0x" + data.hex(),
                        type_label=type_label,
                    )
            else:
                return DecodedValue(
                    raw=raw_hex,
                    decoded="0x" + data.hex(),
                    type_label=type_label,
                )
        else:
            # Long encoding: length*2+1 in slot, data at keccak256(slot)
            return DecodedValue(
                raw=raw_hex,
                decoded=length,
                type_label=f"{type_label} length",
            )

    @staticmethod
    def inspect_dynamic_bytes_slot(raw_value: bytes) -> tuple[int, bool]:
        """Return the payload length and whether it is inline."""
        if len(raw_value) < 32:
            raw_value = raw_value.rjust(32, b"\x00")
        if len(raw_value) != 32:
            raise ValueError("Dynamic bytes base value must be exactly 32 bytes")

        last_byte = raw_value[-1]
        if last_byte & 1 == 0:
            length = last_byte // 2
            if length > 31:
                raise ValueError("Invalid short dynamic bytes length")
            return length, True

        length = (int.from_bytes(raw_value, "big") - 1) // 2
        if length < 32:
            raise ValueError("Invalid long dynamic bytes length")
        return length, False

    def decode_dynamic_bytes_value(
        self,
        base_value: bytes,
        data_values: list[bytes],
        type_label: str = "string",
    ) -> DecodedValue:
        """Decode a complete Solidity string or dynamic bytes value."""
        if len(base_value) < 32:
            base_value = base_value.rjust(32, b"\x00")
        length, is_inline = self.inspect_dynamic_bytes_slot(base_value)

        if is_inline:
            payload = base_value[:length]
        else:
            required_words = (length + 31) // 32
            if len(data_values) != required_words:
                raise ValueError(
                    "Dynamic bytes data does not contain the complete payload"
                )
            if any(len(value) != 32 for value in data_values):
                raise ValueError("Dynamic bytes data words must be exactly 32 bytes")
            payload = b"".join(data_values)[:length]

        raw = "0x" + payload.hex()
        if type_label.lower() == "string":
            try:
                decoded: Any = payload.decode("utf-8")
            except UnicodeDecodeError:
                decoded = raw
        else:
            decoded = raw
        return DecodedValue(
            raw=raw,
            decoded=decoded,
            type_label=type_label,
        )

    def decode_dynamic_bytes_data_slot(
        self, raw_value: bytes, type_label: str = "string", data_offset: int = 0
    ) -> DecodedValue:
        """
        Decode a data slot for a long dynamic bytes/string.

        These slots contain raw string/bytes data (32 bytes per slot).
        """
        if len(raw_value) < 32:
            raw_value = raw_value.rjust(32, b"\x00")

        raw_hex = "0x" + raw_value.hex()

        if type_label == "string":
            # Try to decode as UTF-8
            # Trim trailing nulls for display
            trimmed = raw_value.rstrip(b"\x00")
            try:
                decoded_str = trimmed.decode("utf-8")
                return DecodedValue(
                    raw=raw_hex,
                    decoded=decoded_str,
                    type_label=f"{type_label}[data:{data_offset}]" if data_offset > 0 else f"{type_label}[data]",
                )
            except UnicodeDecodeError:
                pass

        return DecodedValue(
            raw=raw_hex,
            decoded="0x" + raw_value.hex(),
            type_label=f"{type_label}[data:{data_offset}]" if data_offset > 0 else f"{type_label}[data]",
        )
