# Releasing llm_inspector

`llm_inspector`'s version is single-sourced from `llm_inspector/__init__.py` (`__version__`), which feeds both `pyproject.toml` (`dynamic = ["version"]`) and `llm_inspector/server.py`.

---

## 1. Prepare Release

1. Update `__version__` in `llm_inspector/__init__.py` (e.g. `0.5.0`).
2. Update `CHANGELOG.md` with the release date and user-facing changes under `## [X.Y.Z] - YYYY-MM-DD`.
3. Run the full verification suite:
   ```bash
   pytest -W "error::DeprecationWarning:llm_inspector"
   ```

## 2. Build & Validate Artifacts Locally

```bash
rm -rf dist build *.egg-info
python -m build
python -m twine check dist/*
python scripts/check_dist.py dist
python scripts/smoke_test.py --dist-dir dist
```

## 3. Publish & Verify on TestPyPI

```bash
python -m twine upload --repository testpypi dist/*
```

Install from TestPyPI into a fresh temporary venv outside the repository and run the smoke checks:

```bash
python -m venv /tmp/testpypi_venv
/tmp/testpypi_venv/bin/python -m pip install \
  --index-url https://test.pypi.org/simple/ \
  --extra-index-url https://pypi.org/simple/ \
  "llm-inspector==X.Y.Z"

# Verify quickstart, CLI, and non-loopback guardrail from a clean directory:
/tmp/testpypi_venv/bin/python -c "import llm_inspector; llm_inspector.auto(); print(llm_inspector.__version__)"
/tmp/testpypi_venv/bin/llm-inspector --help
```

*(On Windows, pass `--dist-dir` wheel or test `llm-inspector` via `\tmp\testpypi_venv\Scripts\`.)*

## 4. Publish to PyPI

### Option A: Automated Trusted Publishing (Recommended)

Commit your version bump & changelog updates, push `main` (or release PR merge), then tag and push:

```bash
git tag -a vX.Y.Z -m "Release vX.Y.Z"
git push origin vX.Y.Z
```

`.github/workflows/release.yml` runs automatically on `v*` tags:
1. Builds `sdist` and `wheel`, checks metadata/artifacts (`twine check` + `scripts/check_dist.py`), and runs `scripts/smoke_test.py`.
2. Waits for manual reviewer approval on the GitHub `pypi` deployment environment, then publishes via OIDC Trusted Publishing.

### Option B: Manual Twine Upload

```bash
python -m twine upload dist/*
git tag -a vX.Y.Z -m "Release vX.Y.Z"
git push origin vX.Y.Z
```

## 5. Create the GitHub Release

Extract the `CHANGELOG.md` section for `X.Y.Z` into release notes and publish the GitHub release:

```bash
gh release create vX.Y.Z --title "vX.Y.Z" --notes-file RELEASE_NOTES.md
```
