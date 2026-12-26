Recorded read-only on 2026-11-08 from the reference node, a Jetson Orin Nano Super (L4T R39, Ubuntu 24.04), as an unprivileged user.
root/ mimics / for src/health.ts; the other files are raw command and Ollama API output. thermal_zone2 has no temp file because
reading it fails on the real device. Checked for host names, addresses, account names and keys: there are none.
Every file here is read by test/health.test.ts.
