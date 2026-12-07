# GitHub Actions Artifact Which

A rerun can leave two GitHub Actions artifacts with the same name under one run ID. When you need the exact build or test report, this command lists each match with its ID, creation time, expiry and reported digest. When several matches are available, rerun it with the artifact ID you want.

## Try it

The example runs offline with Python 3.10 or newer.

```sh
git clone --branch v0.1.0 https://github.com/ByungwoongYoo/gh-artifact-which.git
cd gh-artifact-which
python artifact_which.py --repo example-org/example-repo --run 42 --name test-report --from-json examples/rerun.json
```

The bundled example is synthetic. It lists IDs `202` and `201` and exits with status 1. Add `--id 202` to show the example GitHub link and exit with status 0.

For a live run, install and sign in with the GitHub CLI. Install the Python command from the source tag.

```sh
python -m pip install git+https://github.com/ByungwoongYoo/gh-artifact-which.git@v0.1.0
artifact-which --repo OWNER/REPO --run RUN_ID --name ARTIFACT_NAME
artifact-which --repo OWNER/REPO --run RUN_ID --name ARTIFACT_NAME --id ARTIFACT_ID
```

Use `--json` for machine-readable output. Exit status 0 means one available artifact or an available explicit selection. Status 1 covers an ambiguous listing, a requested ID that is missing or expired, or no available match. Status 2 means an input or API error.

## What the listing tells you

The command reads artifact metadata through `gh api` and shows the digest recorded by GitHub. Artifact links may require sign-in and expire with the file. A saved response reflects the expiry status at the time of capture. [GitHub Actions artifacts API](https://docs.github.com/en/rest/actions/artifacts#list-workflow-run-artifacts)

The API lists artifacts for the run and omits the attempt number for individual artifacts. Creation times show when GitHub recorded each artifact. To trace one to its producing job, save the artifact ID from the upload step alongside the job or attempt. [Actions upload outputs](https://github.com/actions/upload-artifact#outputs)

A GitHub CLI issue describes two archives with the same name and a download that selected the earlier one. A later public PMD run also listed two available artifacts named `pmd-regression-tester`, with different IDs and digests, when checked on December 7, 2026. [GitHub CLI issue](https://github.com/cli/cli/issues/12437) · [PMD run](https://github.com/pmd/pmd/actions/runs/47533490604)

## Tests

```sh
python -m unittest discover -s tests
```
