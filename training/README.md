# Training ARCON's small model

It learns to turn an everyday sentence into the step ARCON should take. What it is not sure of goes to the big model.

- `examples.py` writes `learn.jsonl` and `test.jsonl` (ways of saying things that are not in `learn.jsonl`).
- `real.jsonl`: the user's own sentences from 27 December 2026, with the right step. An exam only. Private: stays on this PC. Some of its wordings are also in `learn.jsonl`, so `test.jsonl` is the stricter exam.
- `train.py` learns and takes the exam. It needs 5 GB of free graphics memory, so ARCON on the PC and games must be closed.
- Not connected to ARCON yet. That only happens if the exam is clearly better than what ARCON does now.
- `guard.py`: rules and checks on each step (also in `../voice-test/trial.py`; keep both alike). `forms.json`: ARCON's commands, written by `examples.py`.
- `shrink.py` writes `model/arcon-steps.gguf`; `Modelfile` puts it into the local engine as `arcon-steps`. `small_exam.py` takes the exams with it.
- `fresh.jsonl`: written by hand, never in the training. The rules in `guard.py` were made after seeing its mistakes, so round three needs a new one.
- `round1/`: the first round.
