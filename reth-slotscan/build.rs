use std::{env, error::Error, path::Path};

fn main() -> Result<(), Box<dyn Error>> {
    reth_node_version_build::emit_version_metadata()?;

    // The binary is built in SlotScan's checkout. Identify the embedded Reth
    // separately, using the same revision that Cargo uses to build it.
    let manifest: toml::Value = toml::from_str(include_str!("Cargo.toml"))?;
    let revision = manifest["dependencies"]["reth-node-core"]["rev"]
        .as_str()
        .ok_or("missing Reth revision")?;
    if revision.len() != 40 || !revision.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err("Reth must be pinned to a full commit".into());
    }
    println!("cargo:rustc-env=SLOTSCAN_RETH_REV={revision}");

    // Cargo's PROFILE reports 'release' for custom profiles like maxperf.
    let out = env::var("OUT_DIR")?;
    let profile = Path::new(&out)
        .ancestors()
        .find(|p| p.ends_with("build"))
        .and_then(Path::parent)
        .and_then(Path::file_name)
        .and_then(|name| name.to_str())
        .ok_or("missing Cargo profile in OUT_DIR")?;
    println!("cargo:rustc-env=SLOTSCAN_BUILD_PROFILE={profile}");
    Ok(())
}
