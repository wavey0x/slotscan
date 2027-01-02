use reth_node_core::version::{
    RethCliVersionConsts, try_init_version_metadata, unknown_version_metadata,
};
use std::borrow::Cow;

const SLOTSCAN_VERSION: &str = env!("CARGO_PKG_VERSION");
const SLOTSCAN_COMMIT: &str = env!("VERGEN_GIT_SHA");
const RETH_COMMIT: &str = env!("SLOTSCAN_RETH_REV");
const PROFILE: &str = env!("SLOTSCAN_BUILD_PROFILE");

pub fn init() {
    try_init_version_metadata(slotscan_version_metadata())
        .expect("Reth version metadata must be initialized before the CLI is parsed");
}

fn slotscan_version_metadata() -> RethCliVersionConsts {
    // The build helper stamps the calling binary. Keep the linked Reth
    // library's version and pinned commit for the database and wire protocol.
    let build = reth_node_core::reth_version_metadata!();
    let reth_version = unknown_version_metadata().cargo_pkg_version;
    let peer_version = format!(
        "reth/v{reth_version}-{}/{}",
        &RETH_COMMIT[..7],
        build.vergen_cargo_target_triple
    );
    let short_version = format!("{SLOTSCAN_VERSION} (Reth {reth_version})");
    let long_version = format!(
        "Version: {SLOTSCAN_VERSION}\n\
         SlotScan Commit: {SLOTSCAN_COMMIT}\n\
         Reth Version: {reth_version}\n\
         Reth Commit: {RETH_COMMIT}\n\
         Build Timestamp: {}\n\
         Build Features: {}\n\
         Build Profile: {PROFILE}",
        build.vergen_build_timestamp, build.vergen_cargo_features,
    );

    RethCliVersionConsts {
        name_client: Cow::Borrowed("SlotScan Reth"),
        cargo_pkg_version: reth_version,
        vergen_git_sha_long: Cow::Borrowed(RETH_COMMIT),
        vergen_git_sha: Cow::Borrowed(&RETH_COMMIT[..8]),
        build_profile_name: Cow::Borrowed(PROFILE),
        p2p_client_version: Cow::Owned(peer_version),
        short_version: Cow::Owned(short_version),
        long_version: Cow::Owned(long_version),
        ..build
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn downstream_identity_preserves_upstream_protocol_metadata() {
        let metadata = slotscan_version_metadata();
        let version = SLOTSCAN_VERSION.split_once("-slotscan.").unwrap().0;
        assert_eq!(metadata.cargo_pkg_version, version);
        assert_eq!(metadata.vergen_git_sha_long, RETH_COMMIT);
        assert_eq!(metadata.vergen_git_sha, &RETH_COMMIT[..8]);
        assert_eq!(
            metadata.p2p_client_version,
            format!(
                "reth/v{version}-{}/{}",
                &RETH_COMMIT[..7],
                env!("VERGEN_CARGO_TARGET_TRIPLE")
            )
        );
        assert_eq!(
            metadata.extra_data,
            reth_node_core::version::default_extra_data()
        );
    }

    #[test]
    fn cli_distinguishes_build_and_embedded_client() {
        let metadata = slotscan_version_metadata();
        assert_eq!(metadata.name_client, "SlotScan Reth");
        let lines: Vec<_> = metadata.long_version.lines().collect();
        assert_eq!(lines[0], format!("Version: {SLOTSCAN_VERSION}"));
        assert_eq!(lines[1], format!("SlotScan Commit: {SLOTSCAN_COMMIT}"));
        assert_eq!(
            lines[2],
            format!("Reth Version: {}", metadata.cargo_pkg_version)
        );
        assert_eq!(lines[3], format!("Reth Commit: {RETH_COMMIT}"));
        assert_eq!(lines[6], format!("Build Profile: {PROFILE}"));
        assert!(!matches!(PROFILE, "build" | "unknown"));
    }
}
