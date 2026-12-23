# Source and redistribution

Bundled with Tela Desktop so the prompt assistant can run offline and produce a
stable MiniMax H3 format. Redistribution with the application is permitted by the
skill owner (confirmed 2026-12-13).

Copied from `C:\Users\mailz\.dsh\skills\h3-prompt-writing` on 2026-12-13.

| File | SHA256 |
| --- | --- |
| `SKILL.md` | `7955af06f62297e31d22202602781130dcb7171328191882c6b71fca31c614a4` |
| `references/base-en.txt` | `6d95d713e1e61aa953b60f51d0184c3504752f38741d02470652a3c14ab48130` |
| `references/ref-en.txt` | `cb659e9b339acb4e75a75166b1043bd053c6dbb01c845fa3b49b32e02aed003e` |

`compact.md` is authored for Tela Desktop as a context-limited fallback. It is not
part of the upstream skill.

When updating the upstream skill, replace the three copied files, update the
hashes above, and re-run `tests/test_prompt_h3.py` plus the bundled-resource test.
