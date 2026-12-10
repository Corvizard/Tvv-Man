# Contributing to TVV Man

TVV Man is maintained by **Corvizard**. It is a single-person project, not a team, and it
is kept deliberately small (see the design note at the end).

## Questions and bug reports

Use **GitHub Issues**: <https://github.com/Corvizard/Tvv-Man/issues>. There is no mailing
list, chat server or support address.

When something goes wrong, please include:

- the TVV Man version (the release tag, e.g. `v0.8`), and whether you use the AppImage,
  the Windows zip, or run from source;
- your operating system and version;
- the output of `ffmpeg -version`;
- what you did, what you expected, and what happened;
- for a channel problem, its **Logs** tab, or `tvvman.log` in the data folder.

A screenshot helps when the problem is on screen. Logs show your folder and file names:
remove anything you'd rather not make public before posting them.

## Security problems

Please don't report a security problem in a public issue. Use **Report a vulnerability** on
the repository's **Security** tab, which reaches the maintainer privately. More in
[SECURITY.md](SECURITY.md).

## Code changes

Pull requests are read, but this is not a project that promises to accept outside changes.
The owner's standing principles are **extensible, efficient, minimal — as simple as
possible**, and a change that does not fit them will be declined however good it is.
Open an issue first for anything larger than a small fix, so the direction can be agreed
before you write it.

By sending a change you confirm you have the right to send it, under the project's MIT
licence.

## What stays out

- No personal data in program files: no real names, machine names, paths, channel or show
  names, or tokens.
- No new runtime dependencies without a reason that fits the principles above.
- User-facing text explains *why*, and user docs change in the same commit as the
  behaviour they describe.
