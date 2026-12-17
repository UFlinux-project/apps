//! Build-only entry point for the fork's "prepare --download" backend.
//! The packaged launcher's main() requires an already installed client.
use horizon_launcher::backend::{self, MinecraftFrom, Preparer};
use std::{env, error::Error, fs, os::unix::fs::symlink, path::PathBuf};

fn main() -> Result<(), Box<dyn Error>> {
    let mut args = env::args_os().skip(1);
    let preparer = fs::canonicalize(args.next().ok_or("missing horizon-prepare")?)?;
    let output = PathBuf::from(args.next().ok_or("missing resources directory")?);
    let home = PathBuf::from(env::var_os("HORIZON_LAUNCHER_HOME").ok_or("missing scratch home")?);
    if !home.is_absolute() || !output.is_absolute() || home != backend::data_dir() {
        return Err("expected absolute build scratch paths".into());
    }

    // A standalone version with its own preparer binary. Keep its imports,
    // exporter output and the launcher's download store out of Cargo's cache.
    let tag = "uflinux-training";
    let root = backend::version_dir(tag);
    fs::create_dir_all(root.parent().unwrap())?;
    fs::create_dir(&root)?;
    let source = env::current_dir()?;
    for item in ["research-lock.json", "mods"] {
        symlink(source.join(item), root.join(item))?;
    }
    symlink(preparer, root.join("horizon-prepare"))?;
    fs::write(root.join(".installed"), [])?;

    // Use the launcher's pinned manifests, checked transfers, retries and JDK
    // selection. Without a bundled preparer source tree it returns a Command.
    let (plan, _) = backend::preparer(tag, &home.join("minecraft"), MinecraftFrom::Mojang, &|s| {
        eprintln!("{s}")
    })?;
    let Preparer::Process(mut command) = plan else {
        return Err("expected the standalone horizon-prepare command".into());
    };
    let status = command
        .arg("--complete")
        .arg("--output")
        .arg(output)
        .status()?;
    if !status.success() {
        return Err(format!("Horizon resource preparation failed ({status})").into());
    }
    Ok(())
}
