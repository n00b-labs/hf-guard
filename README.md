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

```
hf-guard install
```

Or build it yourself with [Rust](https://rustup.rs): `cargo install --git https://github.com/m-bo-one/hf-guard`, then
`hf-guard install`.

Restart your terminals and editor. The program copies itself to `~/.hf-guard`, so the download can be deleted. Needs
Git 2.54+; uploads from Python need Python 3.8+. Tested on Windows only. On Linux and macOS `install` prints one line to
add to your shell profile.

To remove it: `hf-guard uninstall`.

## Use

A bad upload is refused:

```
hf-guard: this upload would publish private data of this machine. Nothing from this check was sent.
  config.json:1: path: C:\Users\someone\model
```

| To | Do |
|---|---|
| check a folder yourself | `~/.hf-guard/hf-guard scan <folder>` |
| allow a false alarm | add the path it shows, or a folder above it, to `~/.hf-guard/allow.txt` |
| block your own words, such as your name | add them to `~/.hf-guard/deny.txt` |
| skip the check once | set `HF_GUARD_SKIP=1` |

`install` creates both files, one entry per line. A name, an e-mail or a phone number is found in any usual spelling.
See what to write in them: [allow.txt](examples/allow.txt), [deny.txt](examples/deny.txt).

## Limits

Not checked: uploads through the website, WSL, Docker, non-Python uploaders, `python -I`, `-E` or `-S`,
`git push --no-verify`, compressed parquet data, PDF, text drawn in a picture.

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
