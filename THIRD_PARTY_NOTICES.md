# Third-party notices

OpenAssist is licensed under the MIT License (see `LICENSE`).

This file carries the licence notices of third-party code that is shipped or copied. Most of this
repository's dependencies are declared in manifests and fetched at install time, so they are not
redistributed here and are not listed below; the authoritative record of every one of them -- its
licence, its version and the verdict that admitted it -- is `config/vendors.json`, readable with
`openassist vendors`. That file is computed and tested; this one is not a second copy of it, on purpose.

What IS redistributed is the built front-end bundle in the image (the UI build's output, which is
not kept in git), which contains third-party code compiled into it, and the gateway binary, which compiles in the Go shell parser
`mvdan.cc/sh/v3` (BSD-3-Clause, its notice reproduced after the bundle's). Those attributions follow.

```text
--- attributions in the built bundle ---
Copyright (c) Meta Platforms, Inc. and affiliates. -- React and react-dom (MIT)
Copyright (c) Facebook, Inc. and its affiliates. -- React, earlier headers retained by the build (MIT)
Copyright (c) Remix Software Inc. -- React Router (MIT)
Copyright (c) 2016, Daniel Martí -- mvdan.cc/sh/v3, compiled into the gateway binary (BSD-3-Clause)
--- end attributions ---
```

The licence of mvdan.cc/sh/v3, as published at v3.14.1:

```text
Copyright (c) 2016, Daniel Martí. All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

   * Redistributions of source code must retain the above copyright
notice, this list of conditions and the following disclaimer.
   * Redistributions in binary form must reproduce the above
copyright notice, this list of conditions and the following disclaimer
in the documentation and/or other materials provided with the
distribution.
   * Neither the name of the copyright holder nor the names of its
contributors may be used to endorse or promote products derived from
this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

The block above names the copyright holders whose notices appear in the built JavaScript. It is
maintained by hand and no test checks it, so a dependency change that adds or drops a holder edits it.

## Pasted sources

Text and code copied into this repository from another project are listed here,
one line each: `<name> -- <copyright> -- <licence> -- <where> -- <what and from which commit>`. A
file that was copied carries a `Source: <name>` line in its first 40 lines (a `source:` key in a
SKILL.md's frontmatter), and `tests/repo/test_notice_sources.py` walks `core/skills/bundled/` and fails when a header names a
source that is not on a line below. A SKILL.md's header also names the commit it was taken at, and that
commit must be on the source's line.

```text
--- attributions in pasted sources ---
Hermes Agent -- Copyright (c) 2025 Nous Research -- MIT -- https://github.com/NousResearch/hermes-agent -- the skill recipes under core/skills/bundled/ other than curate, taken at commit b51e8b850494e0a95a4b410c3d9b9a26df9ae261
--- end pasted sources ---
```

The licence of the Hermes Agent sources above, as published at that commit:

```text
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
