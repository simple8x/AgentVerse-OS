// Embed the three runtime components into cloudd. A missing or invalid component is
// a release build error: never produce a cloudd that silently skips installation.
fn main() {
    println!("cargo:rerun-if-changed=static");
    for entry in walk("static") {
        println!("cargo:rerun-if-changed={entry}");
    }

    // A release build supplies this path explicitly. Its presence makes every
    // embedded runtime component mandatory; ordinary developer builds and tests
    // remain possible before those separately-built binaries exist.
    println!("cargo:rerun-if-env-changed=CLOUDD_EMBEDDED_COMPONENT_MANIFEST");
    let manifest_path = std::env::var_os("CLOUDD_EMBEDDED_COMPONENT_MANIFEST")
        .map(std::path::PathBuf::from);
    let require_components = manifest_path.is_some();

    let mut components = Vec::new();
    embed(
        "../agentd/target/release/cloudos-agentd",
        "cloudos-agentd",
        require_components,
        &mut components,
    );
    embed(
        "../agentd/target/x86_64-unknown-linux-musl/release/cloudos-agentd",
        "cloudos-agentd-musl",
        require_components,
        &mut components,
    );
    embed(
        "../agents/target/release/cloudos-agents",
        "cloudos-agents",
        require_components,
        &mut components,
    );

    if let Some(manifest_path) = manifest_path {
        let manifest = serde_json::to_vec_pretty(&components)
            .expect("serialize embedded component manifest");
        // Do not infer Cargo's target directory from OUT_DIR: target-dir
        // overrides and future Cargo layout changes must not split paths.
        let parent = manifest_path
            .parent()
            .expect("embedded component manifest path must have a parent");
        std::fs::create_dir_all(parent)
            .expect("create embedded component manifest directory");
        std::fs::write(&manifest_path, manifest)
            .expect("write embedded component manifest");
        println!(
            "cargo:warning=embedded component manifest: {}",
            manifest_path.display()
        );
    }
}

#[derive(serde::Serialize)]
struct Component {
    name: String,
    sha256: String,
    size: u64,
}

fn embed(
    src: &str,
    name: &str,
    required: bool,
    components: &mut Vec<Component>,
) {
    use sha2::{Digest, Sha256};

    let src_path = std::path::Path::new(src);
    println!("cargo:rerun-if-changed={}", src_path.display());
    let bytes = match std::fs::read(src_path) {
        Ok(bytes) => bytes,
        Err(error) if !required => {
            println!(
                "cargo:warning=optional embedded component {name} unavailable at {}: {error}",
                src_path.display()
            );
            let destination = std::path::PathBuf::from(
                std::env::var_os("OUT_DIR").expect("OUT_DIR is set by Cargo"),
            )
            .join(name);
            std::fs::write(destination, []).expect("write empty development component");
            return;
        }
        Err(error) => {
            panic!(
                "required embedded component {name} missing at {}: {error}",
                src_path.display()
            );
        }
    };
    assert!(
        bytes.len() >= 64,
        "required embedded component {name} is empty or shorter than an ELF64 header"
    );
    assert!(
        bytes.starts_with(b"\x7fELF") && bytes[4] == 2 && matches!(bytes[5], 1 | 2) && bytes[6] == 1,
        "required embedded component {name} is not a valid ELF64 header"
    );

    let destination = std::path::PathBuf::from(
        std::env::var_os("OUT_DIR").expect("OUT_DIR is set by Cargo"),
    )
    .join(name);
    std::fs::write(&destination, &bytes).expect("write embedded component");
    let embedded_bytes =
        std::fs::read(&destination).expect("read back embedded component from OUT_DIR");
    assert_eq!(
        embedded_bytes, bytes,
        "embedded component {name} differs after writing to OUT_DIR"
    );
    let sha256 = format!("{:x}", Sha256::digest(&embedded_bytes));
    components.push(Component {
        name: name.to_owned(),
        sha256,
        size: embedded_bytes.len() as u64,
    });
}

fn walk(dir: &str) -> Vec<String> {
    let mut entries = Vec::new();
    if let Ok(read_dir) = std::fs::read_dir(dir) {
        for entry in read_dir.flatten() {
            let path = entry.path();
            if path.is_dir() {
                entries.extend(walk(path.to_str().expect("static path is UTF-8")));
            } else {
                entries.push(path.to_string_lossy().into_owned());
            }
        }
    }
    entries
}
