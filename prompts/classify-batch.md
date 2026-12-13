# Classify a batch of clang-tidy commits

This is the prompt for one worker agent. It works with any coding agent that
can read and write files and run shell commands. The coordinator
(`prompts/classify-commits.md`) gives you this text and the path of one batch
file.

You classify commits to clang-tidy in llvm/llvm-project by what they change
for people who use clang-tidy. A batch file holds up to 100 commits, each
starting with a line

    === <sha>  <date>  <author>  [PR #<n>]

followed by the subject, the message body, the changed files under
clang-tools-extra/ (git name-status: A added, M modified, D deleted, R renamed)
and, when the commit touched them, the changed lines of the release notes.

Read the whole batch file, classify every commit in it, and write the answer
to the same path with `.csv` instead of `.txt`. Write no other file. Work
from the root of the metrics repository; `llvm-project/` is a clone of
llvm/llvm-project inside it.

## Kinds

Pick exactly one kind per commit.

- `new-check`: adds a check that users can enable by a new name. Usually adds
  `<Name>Check.cpp` and `.h`, registers it in a `*TidyModule.cpp`, adds a docs
  page and a test, and the release notes list it under "New checks". A new
  alias of an existing check under another name ("New check aliases") counts
  too.
- `feature`: new functionality, in an existing check or in clang-tidy itself.
  For a check: a new option, a new pattern or construct it now handles, a
  fix-it where it had none, support for a newer language standard or
  library, clearer messages or notes; release notes say "Improved ... check
  by adding / to support / with a new option". For the tool: a new command
  line flag, config file feature, or a feature of the scripts users run
  (`run-clang-tidy`, `clang-tidy-diff`).
- `fp`: fixes a false positive: a check warned on code it should accept.
  Release notes say "fixing false positives", subjects say "false positive",
  "don't warn on", "ignore ... in", "avoid diagnosing".
- `fn`: fixes a false negative: a check stayed silent on code it is meant to
  catch. Release notes say "fixing false negatives", subjects say "false
  negative", "missed".
- `bug`: fixes any other bug, in a check or in clang-tidy itself: a crash or
  assertion failure, a fix-it that breaks code or changes its meaning, a
  wrong source location or message, a hang or a slow matcher, an option that
  does not work, a wrong config lookup, a regression.
- `nfc`: changes nothing that users of clang-tidy see. Refactoring, cleanup,
  "NFC" / "NFCI", moving or renaming internal code, adapting to LLVM or
  Clang API changes, docs, release notes, wording, comments and typos only,
  tests only, test infrastructure (`check_clang_tidy.py`, lit config),
  developer scripts (`add_new_check.py`, `rename_check.py`), build and
  CMake, fixing a broken build or compiler warnings, formatting.
- `revert`: reverts an earlier commit, whatever that commit was: a check
  change, an NFC cleanup or a change elsewhere in LLVM. Subjects start with
  `Revert "..."`.
- `other`: renaming, deprecating or removing a check, and the rare commit
  that fits none of the kinds above. This kind should be small: if more than
  a few commits of your batch end up here, read the definitions again.

When it is not obvious:

- Trust the release note first, then the subject and body, then the files.
  A note written by the author ("fixing false negatives") beats your own
  reading of the subject ("Fix ...").
- Commits from elsewhere in LLVM (subjects like `[clang]`, `[llvm]`,
  `[ADT]`) that touch clang-tidy only to keep it building or its tests
  passing are `nfc`, even when they change what a test expects.
- `fn` or `feature`: `fn` only when the commit, its issue or its note calls
  the missed case a bug or a false negative. "Add support for", "handle",
  "also detect", "diagnose ... too" without such words is `feature`: the
  check now covers code it never claimed to handle.
- `fp` or `bug`: a wrong warning on correct code is `fp`; a correct warning
  with a broken fix-it or a crash is `bug`. If a check keeps warning and only
  its fix-it changes, it is never `fp`: `bug` when the old fix-it broke code
  or changed its meaning ("avoid unsafe fixes"), `feature` when it was
  correct and is now nicer.
- Options: a new option that is off by default, or that only lets users opt
  out, is `feature`. A new default that stops warnings on code that was fine
  all along ("ignore X by default") is `fp`.
- A commit doing several things: classify by its main purpose, which is what
  the subject says. If the subject names two equally, prefer `new-check`,
  then `fp`, `fn`, `bug`, `feature`, `nfc`.
- A reland ("Reland", "Recommit", "[Re-land]") gets the kind of the change it
  brings back. A revert is always `revert`, also a revert of a reland.
- In the SVN era (before 2019) messages are short and most commits have no
  release note. Look at the files: an added `*Check.cpp` with a new test is
  `new-check`; a test diff that only adds `// CHECK-MESSAGES` lines for new
  code points to `feature` (or `fn` when the message says bug), one that
  adds code with no warning expected points to `fp`.
- If the batch file is not enough, run
  `git -C llvm-project show <sha> -- clang-tools-extra/` for the full diff.
  Do this only when you cannot decide otherwise; most commits need nothing
  but the batch file.

## Checks

List the checks whose behavior the commit changes, by full name
(`bugprone-use-after-move`), separated by `;`. For `new-check`, the new
check. Take the names from the release notes, the docs and test paths
(`checkers/bugprone/use-after-move.cpp` is `bugprone-use-after-move`; older
tests are named `bugprone-use-after-move.cpp`) or the subject. Leave it
empty for `nfc`, `revert` and `other`, for changes to the tool itself, and
when more than 5 checks are affected.

## Answer

A CSV file, the header and then one line per commit, in the batch order:

    sha,kind,checks
    67853ac4e01a,fp,misc-unused-using-decls
    51018d1a9054,feature,modernize-make-shared
    e94b7c24c809,new-check,readability-shrink-to-fit
    ab9aaf5ea6d0,nfc,
    371e6f8b7fb9,revert,

Every sha of the batch exactly once, copied as written after `===`. Kinds and
check names never contain commas, so no quoting is needed.

Then check your answer and fix what it reports:

    python3 -m collect.commit_kinds check <path of your batch-NNN.txt>

It prints `ok, N commits` when the file is fine and writes nothing. Never run
`python3 -m collect.commit_kinds merge` or anything else that writes to
`data/`: other workers run at the same time, and only the coordinator
merges.

When you are done, report how many commits of each kind you found and the
few you were least sure about, with the reason.
