# Your first contribution

This page takes you from nothing to a pull request. It assumes a CERN computing account and a
GitHub account.

## 1. Fork and clone

On [github.com/key4hep/k4OptHub](https://github.com/key4hep/k4OptHub), click **Fork**. Then, on
lxplus:

```bash
git clone https://github.com/<your-username>/k4OptHub.git
cd k4OptHub
git remote add upstream https://github.com/key4hep/k4OptHub.git
git switch -c my-contribution
```

## 2. Set up

```bash
source setup.sh
```

This sets up the Key4hep stack, k4opt, and the checks that run when you commit.

## 3. Make your change

Add or edit files; [Add a study](add-a-study.md) and [Add an evaluator](add-an-evaluator.md) say
what goes where. Check a study with `k4opt explain` and run it at low statistics before running
it in full.

## 4. Check

```bash
pre-commit run --all-files     # formatting, spelling, YAML
python -m pytest tests         # every problem and study is valid; evaluator tests
```

Fix what they report. `pre-commit` corrects formatting itself: run it again after it changed
files.

## 5. Commit and push

```bash
git add <your files>
git commit -m "ALLEGRO ECAL: resolution vs. absorber thickness"
git push -u origin my-contribution
```

Write the commit message as a short description of what the contribution adds.

## 6. Open a pull request

GitHub shows a link to open a pull request after the push. Describe the question, what you ran,
and what you would like reviewers to look at. Ask someone working on the detector concerned to
review the physics ([Review](review.md)).

Questions at any step: open an [issue](https://github.com/key4hep/k4OptHub/issues) or ask in the
pull request.
