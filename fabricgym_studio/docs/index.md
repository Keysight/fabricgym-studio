# FabricGym Studio

FabricGym Studio is a web interface for FabricGym. It shows a results tree,
and it edits and runs the files of your labs. It installs beside FabricGym as
the `fabricgym-studio` package, which needs `fabricgym` 1.0.0 or newer:

```bash
uv tool install fabricgym-studio
```

It shows a Test Runs list, a page per run, side-by-side comparison of runs,
the installed methodologies and their experiments, and an SQL tab over every
run. Live runs refresh by themselves. Its Labs tab sets up a lab, edits its
files and runs FabricGym's lab commands on it.

- [Using the Dashboard](usage.md) covers starting and stopping it, its
  options, where its files live, and pruning its cache. It also covers
  setting up a lab: Add Lab, the map, the step list and the first smoke test.
- [How Studio Works](internals.md) is for contributors: how Studio is built,
  how it fails, how it protects itself, how it is tested, and its known
  limitations.
