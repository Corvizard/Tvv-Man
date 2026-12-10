# Security

TVV-Man runs a web console and web pages on your machine, and can be reached from the
internet through a Cloudflare Tunnel. Problems that could let someone get in where they
shouldn't are the most important bugs it can have: please report them.

## Reporting a problem

**Please don't open a public issue.** Use **Report a vulnerability** on this repository's
**Security** tab. Only the maintainer sees the report.

Helpful to include:

- the version (release tag) and whether you use the AppImage, the Windows zip or the source;
- which part is affected (console, viewer pages, tunnel, sign-in, uploads, ...) and which
  settings matter (web sign-in on or off, `CONSOLE_HOST`, tunnel hostnames);
- the steps to show it, or a request that does.

This is a one-person project with no service-level promise, but a security report comes
first. Fixes go into a new release, and the release notes say what was fixed. Tell me if you
would like to be credited.

## Supported versions

Only the latest release is fixed. Updating is replacing the program file or folder; your
channels and settings are kept ([DOCUMENTATION.md §14](DOCUMENTATION.md#14-backing-up-moving-and-upgrading)).

## How TVV-Man is meant to be set up

What is protected and what isn't, by design, is in
[DOCUMENTATION.md §9](DOCUMENTATION.md#9-application-settings) (the console) and
[§10](DOCUMENTATION.md#10-watching-away-from-home-optional) (viewer pages, which have no
sign-in of their own).
