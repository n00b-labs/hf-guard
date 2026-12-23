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

Large folders are read by several processes, and files that were clean and have not changed are not read again.

## Install

Needs Python 3.8+ and Git 2.54+. Tested on Windows only.

```
git clone https://github.com/m-bo-one/hf-guard
cd hf-guard
python install.py
```

Restart your terminals and editor. Keep the folder: the guard runs from it. If you move it, run `install.py` again.

To remove it: `python install.py --uninstall`.

## Use

A bad upload is refused:

```
hf-guard: this upload would publish private data of this machine. Nothing from this check was sent.
  config.json:1: path: C:\Users\someone\model
```

| To | Do |
|---|---|
| check a folder yourself | `python hf_guard.py scan <folder>` |
| allow a false alarm | add the path it shows, or a folder above it, to `~/.hf-guard/allow.txt` |
| block your own words, such as your name | add them to `~/.hf-guard/deny.txt` |
| skip the check once | set `HF_GUARD_SKIP=1` |

`install.py` creates both files, one entry per line. A name, an e-mail or a phone number is found in any usual spelling.
See what to write in them: [allow.txt](examples/allow.txt), [deny.txt](examples/deny.txt).

## Limits

Not checked: uploads through the website, WSL, Docker, non-Python uploaders, `python -I`, `-E` or `-S`,
`git push --no-verify`, compressed parquet data, PDF, text drawn in a picture.

## Development

```
git config core.hooksPath .githooks
python tests/run.py
```

The hooks refuse a commit or push of this repository with a local path or a key in it, or with a message that is not
[Conventional Commits](https://www.conventionalcommits.org). The tests need [uv](https://docs.astral.sh/uv/) and git-lfs,
take half a minute and upload nothing.

## License

[MIT](LICENSE)
