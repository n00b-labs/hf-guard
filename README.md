<div align="center">

<img src="assets/logo.svg" width="150" alt="">

# hf-guard

**Stops you from publishing local paths, keys and your git e-mail to the Hugging Face Hub.**

[![tests](https://github.com/m-bo-one/hf-guard/actions/workflows/tests.yml/badge.svg)](https://github.com/m-bo-one/hf-guard/actions/workflows/tests.yml)

</div>

## Why

Training and export tools write paths such as `C:\Users\<you>\runs\...` into checkpoints and configs, and nothing in
the file list shows it. The Hub scans for secrets only after the upload, when the file is already public.

hf-guard checks every upload before it leaves your machine, in every project, with nothing to remember to run:

- `hf upload`, `HfApi`, `push_to_hub`, buckets
- `git push` to huggingface.co, including LFS files and commit e-mails

It looks inside text, `.safetensors`, `.pt`, `.onnx`, `.gguf`, `.npy`, pickles, zip and tar. Pickles are never executed.
In pictures it also checks ComfyUI workflows and GPS coordinates.

It is one small program written in Rust. It reads one to three gigabytes a second, and files that were clean and have
not changed are not read again.

## Install

Download the program for your system from [Releases](https://github.com/m-bo-one/hf-guard/releases) and run it once:

| System | In the folder of the download |
|---|---|
| Windows | `.\hf-guard-1.0.0-windows-x64.exe install` |
| Linux | `chmod +x hf-guard-1.0.0-linux-x64 && ./hf-guard-1.0.0-linux-x64 install` |
| macOS, Apple chip | `chmod +x hf-guard-1.0.0-macos-arm64 && xattr -c hf-guard-1.0.0-macos-arm64 && ./hf-guard-1.0.0-macos-arm64 install` |
| macOS, Intel | the same with `hf-guard-1.0.0-macos-x64` |

Or build it yourself with [Rust](https://rustup.rs): `cargo install --git https://github.com/m-bo-one/hf-guard`, then
`hf-guard install`.

Restart your terminals and editor. The program copies itself to `~/.hf-guard`, so the download can be deleted. On Linux
and macOS `install` prints one line to add to your shell profile.

Something does not work? `~/.hf-guard/hf-guard doctor` tries it for real and says what is wrong and what to do.
`~/.hf-guard/hf-guard doctor --fix` also repairs what it can: the program, the git hook and, on Windows, `PYTHONPATH`.
These commands are for PowerShell, Git Bash, Linux and macOS; in cmd write `"%USERPROFILE%\.hf-guard\hf-guard"` instead
of `~/.hf-guard/hf-guard`.

Needs Git 2.54+; uploads from Python need Python 3.8+. Tested on Windows and Linux; on macOS it is only built.

## Uninstall

```
~/.hf-guard/hf-guard uninstall
```

This removes the git hook, the files for Python and the entry in `PYTHONPATH`; on Linux and macOS delete the line from
your shell profile yourself. Your `allow.txt` and `deny.txt` stay in `~/.hf-guard`, on Windows also the program, because
it is running. Restart your terminals and editor; then you can delete that folder.

## Use

A bad upload is refused:

```
hf-guard: this upload would publish private data of this machine. Nothing from this check was sent.
  config.json:1: path: C:\Users\someone\model
```

| To | Do |
|---|---|
| check a folder yourself | `~/.hf-guard/hf-guard scan <folder>` |
| see whether it is set up right and works | `~/.hf-guard/hf-guard doctor` |
| allow a false alarm | add to `~/.hf-guard/allow.txt` the path it shows or a folder above it, the mark of a key (`key:...`), or the name of a file it could not check |
| block your own words, such as your name | add them to `~/.hf-guard/deny.txt` |
| skip the check once | set `HF_GUARD_SKIP=1` |

`install` creates both files, one entry per line. A name, an e-mail or a phone number is found in any usual spelling.
See what to write in them: [allow.txt](examples/allow.txt), [deny.txt](examples/deny.txt).

## Limits

Not checked: uploads through the website, WSL, Docker, non-Python uploaders, `python -I`, `-E` or `-S`,
`git push --no-verify`, `git lfs push`, compressed parquet data, PDF, text drawn in a picture.

An archive nobody can read here (encrypted, damaged, packed in an unknown way) is refused as `not checked`.

## Development

```
git config core.hooksPath .githooks
cargo build --release
python tests/run.py
```

The hooks refuse a commit or push of this repository with a local path or a key in it, or with a message that is not
[Conventional Commits](https://www.conventionalcommits.org). The tests need [uv](https://docs.astral.sh/uv/) and git-lfs,
take half a minute and upload nothing.

## License

[MIT](LICENSE)
