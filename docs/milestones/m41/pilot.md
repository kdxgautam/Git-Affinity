# M4.1 annotation pilot (for review; no model has been called)

Dataset `relevance-v1` 1.0.0 (`508487ce57dbdff74de21521c7d05d6841e763df19c59e236c158da46a9493c2`), pool run `m41-pool-v1`, rubric `rubric-v1` (`b9a48c1b3c48`), prompt `judge-prompt-v2`, order seed 20261208. Pairs are shown in the judge's request order. Retrieval source, rank and score are hidden from the judge; they are listed here only under 'audit' for your review.

## 1. [te17 · tech_discovery] WebAssembly runtime

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: Wasm runtimes/VMs. Relevant: Wasm toolchains or embedding SDKs. Marginal: apps compiled to Wasm.

**ankhorage/runtime** — Platform-neutral runtime renderer, contracts, and helpers for Ankhorage generated apps.  
Language: HTML · licence: MIT · topics: adapters, ankhorage, app-manifest, bindings, manifest, media, react, react-native, runtime, typescript · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Ankhorage Runtime
Renders Ankhorage application manifests and resolves their runtime bindings, capabilities, events, media, screens, and state.

Provide a platform-neutral runtime boundary that turns portable Ankhorage manifests into rendered application behavior without coupling consumers to a particular host application.

## Basic Usage
`@ankhorage/runtime` owns platform-neutral runtime renderer contracts for generated apps.

Host apps keep router, theme, and other framework-specific behavior outside this package and
inject it at the runtime boundary.

```ts
createRuntimeManifest({
 config: {
 appId: 'demo',
 },
});
```

## Documentation
Open `paradox/index.html` locally in your browser to browse the complete documentation.
```

</details>

audit: sources {"lexical": {"rank": 5, "score": 0.4079347848892212}, "semantic": {"rank": 21, "score": 0.6770081712598999}, "fuzzy_name": {"rank": 1, "score": 0.4000000059604645}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 2. [am01 · ambiguous] go

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: the Go programming language (libraries/tools/learning resources), the board game Go. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**noresponsehq/go** — NoResponse Go SDK  
Language: Go · licence: Apache-2.0 · topics: fraud-prevention, go, noresponse, sdk · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## NoResponse for Go
NoResponse is an identity and people risk engine. Create a person, investigate the accounts and source records behind their identifiers, and keep investigation history. Groups organize people for events, venues and team review. Signup assessment uses the same engine.

Go 1.24+.

Documentation · API reference · Releases

## Install
```sh
go get github.com/noresponsehq/go/v20
```

## Investigate a person
```go
package main

import (
 "context"
 "fmt"
 "log"
 "os"

 noresponse "github.com/noresponsehq/go/v20"
 "github.com/noresponsehq/go/v20/models/components"
)

func main() {
 ctx := context.Background()
 client := noresponse.NewClient(os.Getenv("NORESPONSE_API_KEY"))
 created, err := client.People.Create(ctx, components.WorkspacePersonRequest{
 ExternalID: noresponse.Pointer("case-person-1042"),
 Name: noresponse.Pointer("Jordan Example"),
 Email: noresponse.Pointer("jordan@example.com"),
 }, noresponse.Pointer("case-1042-person-create"))
 if err != nil {
 log.Fatal(err)
 }
 job, err := client.Investigations.Create(ctx, "case-1042-investigation-1", components.InvestigationRequest{
 PersonID: created.Result.Person.ID,
 Depth: components.ScreeningDepthStandard,
 })
 if err != nil {
 log.Fatal(err)
 }
 fmt.Println(job.Result.ID, job.Result.Status, created.Result.Person.ExpiresAt)
}
```

After `investigation.completed`, use `client.Investigations.Get(ctx, investigationID)` to read that investigation's report. Its `Result.Lookup.Records` keep every account and 
```

</details>

audit: sources {"semantic": {"rank": 26, "score": 0.7154489493942254}, "exact_name": {"rank": 1, "score": 0.5}, "fuzzy_name": {"rank": 1, "score": 1.0}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 3. [te07 · tech_discovery] web framework in Rust

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: HTTP/web frameworks written in Rust. Relevant: Rust HTTP servers/routers. Marginal: web apps built with Rust.

**NCI-GDC/gdc-frontend-framework** — (no description)  
Language: TypeScript · licence: Apache-2.0 · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Installation

## Prerequisites
This is a multi-workspace repo that requires npm v11.19.1. The minimum node version is set to v24.22.1.

Node can be downloaded from the official Node.js site. You may also consider using a Node version manager.

Your version of Node may not ship with npm v11.19.1. To install it, run:

```bash
npm install npm@11.19.1
```

If you are using a Node version manager, you can run the following to install the correct version of Node:

```bash
nvm install 24.22.1
```

to use the correct version of Node:

```bash
nvm use 24.22.1
```

## Install Dependencies
From the root of the project, install dependencies by running:

```bash
npm install
```

Installing from the root of the repository is required to avoid
multiple installations of React in the workspaces. When this happens,
React will fail to render.

## Adding Dependencies
Dependencies can also be installed from the root of the repository.
To install a dependency for a specific workspace, you can run:

```bash
npm install --save my-package --workspace=packages/core
```

Since this is a TypeScript project, installing the community type definitions may also be required:

```bash
npm install --save-dev @types/my-package --workspace=packages/core
```

## Development
Run the prototype in dev mode with auto-rebuilding:

```bash
npm run dev
```

By default, this will start a dev server listening to http://localhost:3000

Note: Recompiling the type definitions for core needs to be done manually:

```bash
n
```

</details>

audit: sources {"fuzzy_name": {"rank": 20, "score": 0.3030303120613098}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 4. [me03 · metadata] Python data validation library under a permissive license

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: data/schema validation libraries. Relevant: data quality or parsing libraries with validation. Marginal: form validation in web frameworks. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**i2mint/recode** — Tools to make codecs for time-series serialization and deserialization.  
Language: Python · licence: Apache-2.0 · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## recode
Make codecs for fixed size structured chunks serialization and deserialization of
sequences, tabular data, and time-series.

To install: ```pip install recode```

Docmentation

Make codecs for fixed size structured chunks serialization and deserialization of
sequences, tabular data, and time-series.

The easiest and bigest bang for your buck is ``mk_codec``

```python
>>> from recode import mk_codec
>>> encoder, decoder = mk_codec()
```

``encoder`` will encode a list (or any iterable) of numbers into bytes

```python
>>> b = encoder([0, -3, 3.14])
>>> b
b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x08\xc0\x1f\x85\xebQ\xb8\x1e\t@'

```

``decoder`` will decode those bytes to get you back your numbers

```python
>>> decoder(b)
[0.0, -3.0, 3.14]
```

There's only really one argument you need to know about in ``mk_codec``.
The first argument, called `chk_format`, which is a string of characters from
the "Format" column of the python
format characters

The one we've just been through is in fact

```python
>>> encoder, decoder = mk_codec('d')
```

That is, it will expect that your data is a list of numbers, and they'll be encoded
with the 'd' format character, that is 8-bytes doubles.
That default is good because it gives you a lot of room, but if you knew that you
would only be dealing with 2-byte integers (as in most WAV audio waveforms),
you would have chosen `h`:

```python
>>> encoder, decoder = mk_codec('h')
```

What about those channels?
Well, some 
```

</details>

audit: sources {"lexical": {"rank": 30, "score": 0.4466208219528198}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 5. [nl09 · nl_discovery] sanitize HAR files and logs to remove tokens and personal data

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: redacts secrets/PII from HAR or log files. Relevant: general log/PII redaction tools. Marginal: secret scanners that only detect.

**cleanroom-ai/log-secret-scrubber** — Mask API keys, tokens, cookies, passwords & PII in logs, .env, JSON and HAR files — 100% in your browser. Part of cleanroom-ai.  
Language: JavaScript · licence: Apache-2.0 · topics: cleanroom-ai, devtools, har, in-browser, log-sanitizer, onnx, pii, pii-detection, privacy, redaction, secret-scanning, secrets-detection, security · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
---
title: Log Scrubber
emoji: 🧽
colorFrom: green
colorTo: gray
sdk: static
app_file: index.html
pinned: true
license: apache-2.0
short_description: Mask secrets & PII in logs, .env, JSON & HAR, in-browser
thumbnail: https://huggingface.co/spaces/cleanroom-ai/log-secret-scrubber/resolve/main/assets/social-preview.png
models:
 - onnx-community/bert-small-pii-detection-ONNX
 - gravitee-io/bert-small-pii-detection
tags:
 - secrets-detection
 - secret-scanning
 - log-sanitizer
 - redaction
 - privacy
 - pii
 - pii-detection
 - anonymization
 - har
 - devtools
 - security
 - gdpr
 - onnx
 - in-browser
---

## 🧽 Log Scrubber
**Mask API keys, tokens, cookies, passwords, emails, IPs and names in logs, stack traces, `.env`,
JSON and HAR files before you paste them into an issue, a Slack thread or an AI chat. Nothing is
uploaded.**

👉 **Try it: huggingface.co/spaces/cleanroom-ai/log-secret-scrubber**

```diff
- DEBUG [auth] Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N
+ DEBUG [auth] Authorization: Bearer [JWT_1]
- DEBUG [auth] Cookie: session=9f8e7d6c5b4a39281706f5e4d3c2b1a0; theme=dark
+ DEBUG [auth] Cookie: session=[COOKIE_1]; theme=dark
- INFO [db] DATABASE_URL=postgres://admin:Pr0dP4ss!2026@db01.prod.internal:5432/payments
+ INFO [db] DATABASE_URL=postgres://admin:[PASSWORD_1]@[HOST_1]:5432/payments
- INFO [support] ticket opened by Priya Raman, callback +1 (206) 555-0187
+ INFO [support] ticket opened by [NAME_1], callback [PHONE_1]
```

</details>

audit: sources {"semantic": {"rank": 1, "score": 0.7567721685861907}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 6. [co08 · contribution] how to build from source and run the tests for a C++ graphics plugin

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**ToolGits/ToolCL** — A lightweight C framework focused on simplicity, portability and modular development.  
Language: C · licence: MIT · topics: c, cmake, framework, modular, simple, simple-system, simplicity · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Overview
**ToolCL** is a lightweight C99 framework created by **enzobobdevvideos04-ctrl** and maintained within the **ToolGits** organization.

It provides a small collection of reusable building blocks for C applications while keeping the core simple, modular and dependency-light.

ToolCL is intentionally focused. It is not designed to become a framework that attempts to solve every possible problem in C.

## Why ToolCL?
ToolCL was created to provide a small and practical foundation for C applications without introducing unnecessary complexity.

## Build System
- CMake 3.25+
- CMake Presets
- Optional examples
- Optional 3D examples
- Optional tests
- Optional 3D dependency fetching
- `pkg-config` integration when available
- C99 extensions disabled for a standard C99 build

---

## Requirements

## Building
Clone the repository:

```bash
git clone https://github.com/ToolGits/ToolCL.git
cd ToolCL
```

Configure:

```bash
cmake -S . -B build
```

Build:

```bash
cmake --build build -j"$(nproc)"
```

Run the tests:

```bash
ctest --test-dir build --output-on-failure
```

---

## Full Build
To build the core, examples, 3D examples and tests:

```bash
rm -rf build && \
cmake -S . -B build \
 -DTOOLCL_BUILD_EXAMPLES=ON \
 -DTOOLCL_BUILD_3D=ON \
 -DTOOLCL_BUILD_TESTS=ON && \
cmake --build build -j"$(nproc)" && \
ctest --test-dir build --output-on-failure
```

---

## Core-Only Build
For environments without the optional graphics stack:

```bash
cmake -S . -B build \
 -DTOOLCL_B
```

</details>

audit: sources {"semantic": {"rank": 4, "score": 0.6850095644621853}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 7. [me03 · metadata] Python data validation library under a permissive license

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: data/schema validation libraries. Relevant: data quality or parsing libraries with validation. Marginal: form validation in web frameworks. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**altostra/type-validations** — Data validations library  
Language: TypeScript · licence: MIT · topics: library, typescript, validations · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Type validations
Type validations is a library for creating *type-validator*s: augmented
*type-guard*s
that perform full runtime type-validation and let TypeScript type checker know what a
type may be in a certain context.

## Installation
```sh
$ npm install @altostra/type-validations
```

## Reference
A full reference can be found here.

## `allOf`
Creates *type-validator*s for an
*intersections-type*
from a list of *type-validator*s.

## `anyOf`
Creates *type-validator*s for a
*union-type*
from a list of *type-validator*s.

## `arrayOf`
Given *type-guard* for type `T`, creates a *type-validator* for `T[]`.

## `assertBy`
Create *assertion-functions* from *type-validation* and an error-factory.

## `enumOf`
Creates a *type-validation* that checks if a value is one of the specified values
(using strict equality).

## `is`
Creates a *type-validation* that only allows values that are strictly equal to
the provided value.

## `isEmptyArray`
A *type-validation* that checks if a value is an empty array.

## `isEmptyObject`
A *type-validation* that checks if a value is an empty object.

## `isFunction`
Creates a *type-validation* that checks if a value is a function with a specified length.

## `maybe`
Creates a *type-validation* that checks if a value is of validated type, `undefined`,
and optionally `null`.

## `objectOf`
Creates *type-validation* that checks if a value is an object that all its properties
are validated with the provided validations.

## `recordOf`
Creates *t
```

</details>

audit: sources {"constraint_negative": {"rank": null, "score": null}}; constraint violations None

Your grade (0-3): ____   notes: ____

## 8. [am04 · ambiguous] lightweight server

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: small HTTP/web servers, lightweight application servers or game servers, minimal home servers. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**contexis-cmp/contexis-mcp-server** — A Model Context Protocol (MCP) server for Contexis projects that allows Large Language Models (LLMs) to interact with Contexis projects through the MCP standard. This server provides capabilities for code analysis, exploration, and development assistance.  
Language: Go · licence: MIT · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Contexis MCP Server
A Model Context Protocol (MCP) server for Contexis projects that allows Large Language Models (LLMs) to interact with Contexis projects through the MCP standard. This server provides capabilities for code analysis, exploration, and development assistance.

## What is MCP?
The **Model Context Protocol (MCP)** is an open standard that enables AI assistants and Large Language Models (LLMs) to interact with external tools, data sources, and systems in a structured and secure way. MCP provides a standardized interface for:

- **Tool Integration**: Connecting AI assistants to external APIs, databases, and services
- **Data Access**: Allowing AI to read and analyze files, documents, and structured data
- **Action Execution**: Enabling AI to perform actions like file operations, API calls, and system commands
- **Context Management**: Providing AI with relevant context and information for better responses

## Why MCP for Contexis?
Contexis projects contain rich information about AI agents, contexts, prompts, tools, and memory that can be valuable for AI assistants. The MCP server bridges this gap by:

- **Exposing Contexis Components**: Making contexts, prompts, tools, and memory accessible to AI assistants
- **Standardized Interface**: Using the MCP protocol for consistent and reliable communication
- **Security**: Providing controlled access to project resources with proper validation
- **Extensibility**: Supporting custom capabilities and integrations

## 🛠️
```

</details>

audit: sources {"lexical": {"rank": 11, "score": 0.4244190752506256}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 9. [me08 · metadata] HTTP client library in C++

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: HTTP client libraries. Relevant: networking libraries with HTTP support. Marginal: HTTP servers. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**ForwarderFactory/ff-api** — API backend for Forwarder Factory  
Language: C++ · licence: MIT · topics: api, backend, cpp, cpp23, http, server, socket, wii · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Dependencies
- ssock - for networking, HTTP
- Boost (asio, system, url) - for SMTP mainly
- OpenSSL - SSL/TLS and general cryptography
- yaml-cpp - for configuration files
- SQLite3 - for database (optional, if PostgreSQL is enabled)
- PostgreSQL - for database (optional, if SQLite3 is enabled)
- iconv - for character encoding (probably already installed)
- nlohmann-json - for JSON parsing
- bcrypt (included as a submodule) - more cryptography, hashing passwords
- ffmpeg - validating videos, converting videos
- imagemagick - validating images, converting images
- uglify-js - minifying JavaScript (optional, only needed for production)
- CMake - build system
- C++20 compiler - Would be a pain to program in assembly, wouldn't it?

macOS: `brew install boost openssl yaml-cpp [sqlite3, postgresql] nlohmann-json cmake npm ffmpeg imagemagick`

Debian/Ubuntu: `sudo apt install libboost-all-dev libssl-dev libyaml-cpp-dev libsqlite3-dev libpq-dev nlohmann-json3-dev cmake npm ffmpeg imagemagick libmagick++-dev`

`npm install uglify-js -g` (optional, DO NOT FORGET THE `-g` FLAG!!!)

To install ssock, utilize any available packages if available, otherwise build it yourself.

**Do not forget to recursively clone the repository; wrappers are included automatically in the form of submodules.**

## Building
```bash
git clone --recursive https://github.com/ForwarderFactory/ff-api; cd ff-api
mkdir build; cd build
cmake .. -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local # -DFF_EN
```

</details>

audit: sources {"semantic": {"rank": 26, "score": 0.6717852162994794}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 10. [te17 · tech_discovery] WebAssembly runtime

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: Wasm runtimes/VMs. Relevant: Wasm toolchains or embedding SDKs. Marginal: apps compiled to Wasm.

**adobe/aio-cli** — Adobe I/O Extensible CLI  
Language: JavaScript · licence: Apache-2.0 · topics: adobe, adobe-io, adobe-io-cli, cli · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
aio-cli
=======

Adobe I/O Extensible CLI

* health
* Getting started
* Technical requirements
* Proxy Support
* Usage
* Commands

## health
Health badges for the aio-cli and its plugins and modules

| Module | Version | Downloads | Build Status | Coverage | Issues | Pull Requests |
|---|---|---|---|---|---|---|
| @adobe/aio-cli | | | | | | |
| @adobe/aio-cli-plugin-config | | | | | | |
| @adobe/aio-cli-plugin-console | | | | | | |
| @adobe/aio-cli-plugin-runtime | | | | | | |
| @adobe/aio-cli-plugin-app | | | | | | |
| @adobe/aio-cli-plugin-app-templates | | | | | | |
| @adobe/aio-cli-plugin-auth | | | | | | |
| @adobe/aio-cli-plugin-certificate | | | | | | |
| @adobe/aio-cli-plugin-info | | | | | | |
| @adobe/aio-cli-plugin-events | | | | | | |
| @adobe/aio-cli-plugin-telemetry | | | | | | |
| @adobe/generator-aio-app | | | | | | |
| @adobe/generator-aio-console | | | | | | |

## Getting started
See the Adobe Developer App Builder docs

## Technical requirements
See the App Builder `Setting up Your Environment` doc

## `aio app build`
Build an Adobe I/O App

```
USAGE
 $ aio app build [-v] [--version] [--config-validation] [--actions | -a <value>...] [--web-assets]
 [--force-build] [--content-hash] [--web-optimize] [-e <value>... | ]

FLAGS
 -a, --action=<value>... Build only a specific action, the flags can be specified multiple times, this will set
 --no-publish
 -e, --extension=<value>... Build only a specific extension point, the flags can be specified multiple times
 -
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.6203903555870056}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 11. [me03 · metadata] Python data validation library under a permissive license

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: data/schema validation libraries. Relevant: data quality or parsing libraries with validation. Marginal: form validation in web frameworks. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**StacLabs/stac-validator** — Validator for the stac-spec  
Language: Python · licence: Apache-2.0 · topics: cli, geospatial, stac, validation · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Overview
STAC Validator is a tool to validate STAC (SpatioTemporal Asset Catalog) json files against the official STAC specification. It provides both a command-line interface and a Python API for validating STAC objects.

## Requirements
- Python 3.8+
 - Requests
 - Click
 - Jsonschema

## Install

## Installation from PyPi
```bash
$ pip install stac-valid
```

## Installation from Repo
```bash
$ pip install .
```

or for local development with uv

```bash
$ uv sync --extra dev
```

The Makefile has convenience commands if Make is installed.

```bash
$ make help
```

## Latest News
- **11/30/2026:** 📥 **Schema prefetch for offline validation (v4.9.0)** New `stac-validator prefetch <files>` command and `prefetch_schemas()` API: point them at your STAC objects and they record every schema URI the validator build requests — base schemas, extensions, and nested `$ref`s, including RAM-cache hits — and write them to the disk schema cache (`STAC_VALIDATOR_CACHE_DIR`). Bake that cache into a container image and validation runs with zero network access. Prefetch fails loudly on download errors, unavailable extensions, or an unwritable cache directory, so a "successful" build is guaranteed self-contained. See Prefetching Schemas for usage.

## Documentation
For detailed documentation, please visit our GitHub Pages documentation site.

## Validate STAC json files against the STAC spec.
```bash
$ stac-validator https://raw.githubusercontent.com/radiantearth/stac-spec/master/examples/
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.7899132370948792}, "semantic": {"rank": 4, "score": 0.6762279482159745}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 12. [me08 · metadata] HTTP client library in C++

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: HTTP client libraries. Relevant: networking libraries with HTTP support. Marginal: HTTP servers. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**journy-io/http** — 💌 HTTP library that powers our Node.js SDK  
Language: TypeScript · licence: MIT · topics: http, http-client, library · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## HTTP
HTTP library that powers our Node.js SDK.

## 🤔️ Why another HTTP client?
While fetch is great... It's not yet natively available in Node.js. It's also missing an important feature: an interface.

```ts
interface HttpClient {
 send(request: HttpRequest): Promise<HttpResponse>;
}
```

Let's say you have an API client:

```ts
class API {
 async getUser(id: string): Promise<User> {
 const response = await fetch(/* ... */);

 return await response.json();
 }
}
```

If we want to test this API client, we need to mock HTTP requests. It's really hard to do and often requires magic.

By depending on an interface for an HTTP client we can make this a lot easier:

```ts
class API {
 constructor(private readonly httpClient: HttpClient) {}

 async getUser(id: string): Promise<User> {
 const response = await this.httpClient.send(
 new HttpRequest(/* ... */)
 );

 return JSON.parse(response.getBody());
 }
}
```

In our test we can use `HttpClientFixed`:

```ts
class HttpClientFixed implements HttpClient {
 private lastRequest: HttpRequest | undefined;

 constructor(private readonly response: HttpResponse) {}

 async send(request: HttpRequest): Promise<HttpResponse> {
 this.lastRequest = request;

 return this.response;
 }

 getLastRequest() {
 return this.lastRequest;
 }
}
```

Our test will look something like this:

```ts
test("our API client works", async () => {
 const http = new HttpClientFixed(
 new HttpResponse(
 200,
 new HttpHeaders({ "x-ratelimit-remaining": "200" }),
 '{
```

</details>

audit: sources {"constraint_negative": {"rank": null, "score": null}}; constraint violations None

Your grade (0-3): ____   notes: ____

## 13. [te07 · tech_discovery] web framework in Rust

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: HTTP/web frameworks written in Rust. Relevant: Rust HTTP servers/routers. Marginal: web apps built with Rust.

**acg-box/vibe-style** — AST-based style checker with semantic analysis and safe auto-fixer for deterministic, rule-driven code layout.  
Language: Rust · licence: GPL-3.0 · topics: autofix, cli, code-quality, code-style, developer-tools, github-actions, linter, rust, semantic-analysis, static-analysis, swift · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## vibe-style
Check Rust and Swift source. Apply compiler-validated Rust fixes and Swift numeric formatting.

## Installation

## Build from Source
Use the stable Rust toolchain selected by `rust-toolchain.toml`.

```sh
# Clone the repository.
git clone https://github.com/acg-box/vibe-style
cd vibe-style

# Build both binaries with the shipping release profile.
cargo build --profile final-release --locked --bins

# Install both binaries from the local package.
cargo install --path . --locked
```

The build writes `vstyle` and `cargo-vstyle` to `target/final-release/`.
After installation, use either `vstyle ...` or `cargo vstyle ...`.

To compile and install the published crate instead, run:

```sh
cargo install vibe-style --locked
```

The build script obtains the commit ID from Git in a checkout and from Cargo's
`.cargo_vcs_info.json` in a packaged crate. For the original 0.3.0 release, use
a prebuilt archive or see the 0.3.0 installation notes.

## Development
`rust-toolchain.toml` selects stable Rust. Formatting uses nightly rustfmt.
The local tasks require `cargo-make`, `taplo`, and `cargo-nextest`.
Use the host-managed developer tools and the repository toolchain settings.

```sh
# Correct Rust and TOML formatting.
cargo make fmt

# Check formatting without changing files.
cargo make fmt-check

# Run formatting, Clippy, style checks, and tests.
cargo make check

# Run individual Rust checks or tests.
cargo make check-rust
cargo make test-rust

# Apply Clippy and style fi
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.5393714904785156}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 14. [ki10 · known_item] stdlib numerical library for javascript

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly stdlib-js/stdlib. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**stdlib-js/www** — Website for stdlib, a standard library for JavaScript and Node.js.  
Language: JavaScript · licence: Apache-2.0 · topics: docs, documentation, javascript, nodejs, numeric-computing, scientific-computing, stdlib · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Website
> Website for stdlib, a standard library for JavaScript and Node.js.

Stdlib is a standard library for JavaScript and Node.js, with an emphasis on numerical and scientific computing. The library provides a collection of robust, high performance libraries for mathematics, statistics, streams, utilities, and more. This is the GitHub repository for the stdlib website.

For information on how to develop stdlib, see the main project repository.

---
```

</details>

audit: sources {"lexical": {"rank": 3, "score": 0.5113489031791687}, "semantic": {"rank": 2, "score": 0.7675263507774488}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 15. [te07 · tech_discovery] web framework in Rust

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: HTTP/web frameworks written in Rust. Relevant: Rust HTTP servers/routers. Marginal: web apps built with Rust.

**quisl-framework/QuISL-framework-java** — ⚛️ 👨‍💻 💥 A project based in Quantum Computing and Quantum Information Science. This project was built using Java and JUnit. The QuISL (Quantum Information Science Library) is a Java Library (or Toolbox/Framework), which will act as Simulator of this new technology, as also, will allow to build and study Quantum Circuits, Quantum Algorithms, among many others, using a Object-Oriented Language, such as Java Programming Language.  
Language: Java · licence: MIT · topics: algorithms, computer-architecture, computer-science, computing, framework, information, java, library, quantum, quantum-algorithms, quantum-computing, quantum-framework, quantum-information-science, quantum-library, quantum-mechanics, quantum-physics, quantum-toolbox, quist, science, toolbox · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Description
> A project based in **_Quantum Computing_** and **_Quantum Information Science_**. This project was built using **_Java_** and **_JUnit_**. The **_QuISL (Quantum Information Science Library)_** is a **_Java_** **_Library (or Toolbox/Framework)_**, _which will act as_ **_Simulator_** _of this new technology_, as also, _will allow to build and study_ **_Quantum Circuits_**, **_Quantum Algorithms_**, among many others, using a **_Object-Oriented Language_**, such as **_Java_** **_Programming Language_**.

## E-mails
* quantum.information.science@gmail.com

## E-mails
* ruben.andre.letra.barreiro@gmail.com
* r.barreiro@campus.fct.unl.pt
```

</details>

audit: sources {"lexical": {"rank": 6, "score": 0.47184884548187256}, "fuzzy_name": {"rank": 19, "score": 0.3030303120613098}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 16. [ty10 · typo] rust web framwork

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Same as te07: Highly relevant: web frameworks written in Rust; Relevant: Rust HTTP servers/routers; Marginal: Rust web apps.

**slabsframework/reference-apps** — Four full-stack apps built with the Slabs Rust web framework: Beacon, Campfire, Fizzy, and Writebook. MIT.  
Language: Rust · licence: MIT · topics: agentic-coding, ai-agents, axum, example-apps, full-stack, htmx, maud, reference-implementation, rust, rust-web, server-rendered, slabs, slabs-framework, sqlite, sqlx, tailwindcss, web-framework · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Reference Apps
Four standalone full-stack Rust web applications built on Slabs (`v0.18.1`). Each app lives in its own self-contained directory with its own `Cargo.toml`, `Cargo.lock`, `Dockerfile`, deployment files, `AGENTS.md`, and bundled `.agents/skills/`. Copy any single directory to run or deploy it on its own.

- Homepage: slabsframework.github.io/slabs
- Documentation: slabsframework.github.io/slabs/docs
- Framework source: slabsframework/slabs

## Applications
| App | Domain | Live Demo | Highlights |
| --- | --- | --- | --- |
| `beacon/` | Uptime monitor & status page | beaconprobes.com | Signed-cookie Light/Dark/System theming, live SSE probe terminal, SSRF-safe `ctx.http_client()` probes, AES-256-GCM encrypted monitor credentials & heartbeat secrets, timestamped HMAC incoming webhooks with idempotency, signed URLs & cookies, optimistic offline locking (`409`), managed WebSocket war rooms with presence, `email_layout` alerts, resized PNG logos, and scheduled 60s check + 30-day pruning jobs. |
| `campfire/` | Group chat | slabs-campfire.fly.dev *(read-only demo)* | SSE live rooms, WebSockets with 25-second ping keepalive & online presence, FTS5 message search, emoji boosts, streaming file uploads, `email_layout` notifications, audit log, user bug reports (`ctx.incidents`), cache, and webhook bots. |
| `fizzy/` | Kanban tracker | slabs-fizzy.fly.dev *(read-only demo)* | Passwordless magic links, Bearer API tokens, multi-filter board views, native `<dialog>` card mo
```

</details>

audit: sources {"semantic": {"rank": 12, "score": 0.7296961384830881}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 17. [ki10 · known_item] stdlib numerical library for javascript

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly stdlib-js/stdlib. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**stdlib-js/math-iter-tools-map2** — Create an iterator which invokes a binary function accepting numeric arguments for each iterated value.  
Language: JavaScript · licence: Apache-2.0 · topics: iter, iterable, iterate, iteration, iterator, javascript, map, math, mathematics, node, node-js, nodejs, stdlib, tools, transform · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
About stdlib...

We believe in a future in which the web is a preferred environment for numerical computation. To help realize this future, we've built stdlib. stdlib is a standard library, with an emphasis on numerical and scientific computation, written in JavaScript (and C) for execution in browsers and in Node.js.

The library is fully decomposable, being architected in such a way that you can swap out and mix and match APIs and functionality to cater to your exact preferences and use cases.

When you use stdlib, you can be absolutely certain that you are using the most thorough, rigorous, well-written, studied, documented, tested, measured, and high-quality code out there.

To join us in bringing numerical computing to the web, get started by checking us out on GitHub, and please consider financially supporting stdlib. We greatly appreciate your continued support!

## iterMap2
[][npm-url] [][test-url] [][coverage-url]

> Create an iterator which invokes a binary function accepting numeric arguments for each iterated value.

## Installation
```bash
npm install @stdlib/math-iter-tools-map2
```

Alternatively,

- To load the package in a website via a `script` tag without installation and bundlers, use the ES Module available on the `esm` branch (see README).
- If you are using Deno, visit the `deno` branch (see README for usage intructions).
- For use in Observable, or in browser/node environments, use the Universal Module Definition (UMD) build available on the `umd` bran
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.5149173736572266}, "semantic": {"rank": 6, "score": 0.7449323826947668}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 18. [co13 · contribution] Java library accepting first-time contributors

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**axisvela/praxo-core-java** — PRAXO-CORE (praxocore) Java implementation: embeddable AI agent framework with policy, tools, events, and checkpoints  
Language: Java · licence: MIT · topics: agent-framework, agent-runtime, ai-agent-framework, ai-agents, ai-governance, ai-governance-framework, ai-governance-layer, checkpoints, embeddable, human-in-the-loop, java, jvm, llm, maven, mit, policy, praxo-core, praxocore, tool-authorization, tool-calling · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## PRAXO-CORE for Java
PRAXO-CORE (also written praxocore) is an embeddable, MIT-licensed agent framework. Java implementation of the PRAXO-CORE contract. The normative contract is `spec/`; Go remains the reference implementation.

## Quick start
Install the published package:

```text
Maven: com.axisvela:praxo-core:0.14.0
```

```java
import com.axisvela.praxo.agent.Agent;
import com.axisvela.praxo.agent.AgentOptions;
import com.axisvela.praxo.agent.Session;
import com.axisvela.praxo.model.Message;
import com.axisvela.praxo.model.Request;
import com.axisvela.praxo.model.Response;
import com.axisvela.praxo.tool.FuncTool;
import com.axisvela.praxo.tool.Registry;

var tools = new Registry();
tools.register(new FuncTool("echo", "Echo", args -> args));

var agent = new Agent(new AgentOptions(request -> Response.of(
 Message.assistant("hello", java.util.List.of()))));
var result = agent.run(new Session("session-1"), "hi");
System.out.println(result.output + " " + result.steps);
```

See the full Java README for complete installation, build, and verification commands.

## At a glance
| Field | Value |
| --- | --- |
| Package | `com.axisvela:praxo-core` |
| Registry | Maven Central |
| Install | `Maven: com.axisvela:praxo-core:0.14.0` |
| Source version | `0.15.2` |
| Published version | `0.14.0` |
| Publication status | published 0.14.0; source tag java/v0.15.2 |
| Canonical source tag | `java/v0.15.2` |
| Tier | Core |
| Contract | `SPEC_VERSION` `0.3.0` |
| Documentation | https:
```

</details>

audit: sources {"lexical": {"rank": 5, "score": 0.4963720440864563}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 19. [me08 · metadata] HTTP client library in C++

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: HTTP client libraries. Relevant: networking libraries with HTTP support. Marginal: HTTP servers. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**mfavant/avant** — A Network Messaging Framework for C++.  
Language: C++ · licence: Apache-2.0 · topics: actor-model, async, cpp, docker, epoll, http, io, kqueue, kubernetes, linux, llhttp, lua, luajit, macos, openssl, protobuf, server, threadpool, websocket · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Avant
A Network Messaging Framework for C++.

- Language: C++ 20
- Platform: Linux(x86-64 ARM64) | MacOS(Apple Silicon)
- Protocols: HTTP(S) | TCP Stream(Protobuf) | WebSocket | UDP(Protobuf)
- TLS/SSL: OpenSSL
- Lua: Lua 5.5.1 Release | LuaJIT v2.1 a4c064539ea931274d407e1249b4bb575424a0f4

## Overview
Avant is a modular and extensible network framework for C++, designed to serve as a foundation
for building customized network services rather than providing fixed, opinionated solutions.

It can be used to implement HTTP servers, WebSocket-based services, and high-performance TCP or UDP
communication using Protocol Buffers. Avant also provides an IPC mechanism based on TCP and Protobuf
for internal service communication.

A practical example built on top of Avant is
mapsvr, a game server framework that supports
TCP Protobuf, WebSocket Protobuf, UDP Protobuf, and IPC TCP Protobuf,
with Lua scripting and hot-reload support.

Avant focuses on providing core networking components and infrastructure.
Application-level logic, protocols, and workflows are intentionally left to the user,
allowing maximum flexibility and customization.

Avant is particularly suitable for developers who want to build customized and experimental
network applications in C++ without relying on large, opinionated frameworks such as Boost or
event-driven libraries like libevent. Its clear and approachable codebase exposes core networking
concepts directly, making it easier to design application-specific p
```

</details>

audit: sources {"lexical": {"rank": 30, "score": 0.27654480934143066}, "semantic": {"rank": 7, "score": 0.703832549085173}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 20. [am04 · ambiguous] lightweight server

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: small HTTP/web servers, lightweight application servers or game servers, minimal home servers. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**black-software-Com/Black-Server** — Black Server v1.0 (Open Source) ⬛  
Language: Python · licence: GPL-3.0 · topics: apache, app, black, black-server, black-software, black-tool, blackserver, blacksoftware, database, download, github, kalilinux, localhost, management, os, server, sina-meysami, sinameysami, sql, webserver · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## What Is Black-Server App 🤔?
``` txt
Black Server is software for setting up web servers,
databases and a variety of services ⬛
```

**Installing On Linux & MacOS ⬛**
``` sh
git clone https://github.com/black-software-com/black-server

cd black-server

bash install.sh

./black
```

**Installing On Windows ⬛**

## Method 1
``` txt
# installing git and python:
scoop install git or choco install git
scoop install python or choco install python

git clone https://github.com/black-software-Com/Black-Server

cd black-server

python black
```

## Method 2
``` txt
First Install python

And Installing Black-Server Zip File

And Extract Black-Server File

Open Cmd And Go To The Black-Server (Dir)

And Usage: python black

```

## Black Sofwtare on Community Networks ⬛
---

Github

Instagram

Facebook

Telegram

twitter

YouTube

LinkedIn

Pinterest

Zlink

---

## Gmail Address:
``` txt
blacksoftwarecompany3@gmail.com ⬛
blacksoftwares3@gmail.com
mrprogrammer2938@gmail.com
gg1504722@gmail.com
```
```

</details>

audit: sources {"lexical": {"rank": 4, "score": 0.43956688046455383}, "semantic": {"rank": 13, "score": 0.6771059458508363}, "fuzzy_name": {"rank": 4, "score": 0.30434781312942505}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 21. [ty10 · typo] rust web framwork

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Same as te07: Highly relevant: web frameworks written in Rust; Relevant: Rust HTTP servers/routers; Marginal: Rust web apps.

**acg-box/vibe-style** — AST-based style checker with semantic analysis and safe auto-fixer for deterministic, rule-driven code layout.  
Language: Rust · licence: GPL-3.0 · topics: autofix, cli, code-quality, code-style, developer-tools, github-actions, linter, rust, semantic-analysis, static-analysis, swift · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## vibe-style
Check Rust and Swift source. Apply compiler-validated Rust fixes and Swift numeric formatting.

## Installation

## Build from Source
Use the stable Rust toolchain selected by `rust-toolchain.toml`.

```sh
# Clone the repository.
git clone https://github.com/acg-box/vibe-style
cd vibe-style

# Build both binaries with the shipping release profile.
cargo build --profile final-release --locked --bins

# Install both binaries from the local package.
cargo install --path . --locked
```

The build writes `vstyle` and `cargo-vstyle` to `target/final-release/`.
After installation, use either `vstyle ...` or `cargo vstyle ...`.

To compile and install the published crate instead, run:

```sh
cargo install vibe-style --locked
```

The build script obtains the commit ID from Git in a checkout and from Cargo's
`.cargo_vcs_info.json` in a packaged crate. For the original 0.3.0 release, use
a prebuilt archive or see the 0.3.0 installation notes.

## Development
`rust-toolchain.toml` selects stable Rust. Formatting uses nightly rustfmt.
The local tasks require `cargo-make`, `taplo`, and `cargo-nextest`.
Use the host-managed developer tools and the repository toolchain settings.

```sh
# Correct Rust and TOML formatting.
cargo make fmt

# Check formatting without changing files.
cargo make fmt-check

# Run formatting, Clippy, style checks, and tests.
cargo make check

# Run individual Rust checks or tests.
cargo make check-rust
cargo make test-rust

# Apply Clippy and style fi
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.5393714904785156}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 22. [am01 · ambiguous] go

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: the Go programming language (libraries/tools/learning resources), the board game Go. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**pokemontcgapi/sdk-go** — Go client for the pokemontcgapi.com Pokémon TCG API: cards, sets, illustrators, images and prices that state their source (Cardmarket EUR, TCGplayer USD), Japanese and Chinese lines included.  
Language: Go · licence: MIT · topics: api-client, card-prices, cardmarket, go, golang, pokemon, pokemon-tcg, pokemon-tcg-api, sdk, tcg, tcgplayer, trading-cards · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## pokemontcgapi Go SDK
Go client for the Pokémon TCG API at pokemontcgapi.com: cards,
sets, illustrators, the reference vocabularies and photo recognition, across three print lines,
international, Japanese and Simplified Chinese, with card names in eight locales, images, and prices
that state their source, basis, grade and sample size. The current counts are live at
/v1/status.

**Every data route has a method**: cards, sets, series, artists, sealed products, the dedicated
price routes (current, batch, history, stats, movers, sources), the `/v1/changes` feed, the reference
vocabularies and photo recognition. Account and billing routes (`/v1/me`, keys, checkout) are not
wrapped: they belong to the dashboard.

**Zero dependencies.** Standard library only (`net/http`, `encoding/json`, `mime/multipart`), Go 1.23
or newer. Every method takes a `context.Context`.

Unofficial. Not produced, endorsed, supported by or affiliated with Nintendo, Creatures Inc.,
GAME FREAK inc. or The Pokémon Company International. Pokémon and all related marks are trademarks of
their respective owners.

## Pagination that you never have to think about
Every list method returns a `*Page`, whose `All(ctx)` iterator follows `links.next` for you. For an
initial import of all cards, use the flat card list so pages fill across set boundaries:

```go
page, err := client.Cards.Search(ctx, &pokemontcgapi.CardListParams{Limit: 250, OrderBy: "id"})
if err != nil {
 return err
}
for card, err := range page.All(ctx
```

</details>

audit: sources {"fuzzy_name": {"rank": 15, "score": 0.4285714328289032}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 23. [ki10 · known_item] stdlib numerical library for javascript

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly stdlib-js/stdlib. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**stdlib-js/math-iter-ops-multiply** — Create an iterator which performs element-wise multiplication of two or more iterators.  
Language: JavaScript · licence: Apache-2.0 · topics: arithmetic, iterable, iterate, iterator, javascript, math, mathematics, multiplication, multiply, node, node-js, nodejs, prod, product, stdlib, times · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
About stdlib...

We believe in a future in which the web is a preferred environment for numerical computation. To help realize this future, we've built stdlib. stdlib is a standard library, with an emphasis on numerical and scientific computation, written in JavaScript (and C) for execution in browsers and in Node.js.

The library is fully decomposable, being architected in such a way that you can swap out and mix and match APIs and functionality to cater to your exact preferences and use cases.

When you use stdlib, you can be absolutely certain that you are using the most thorough, rigorous, well-written, studied, documented, tested, measured, and high-quality code out there.

To join us in bringing numerical computing to the web, get started by checking us out on GitHub, and please consider financially supporting stdlib. We greatly appreciate your continued support!

## iterMultiply
[][npm-url] [][test-url] [][coverage-url]

> Create an iterator which performs element-wise multiplication of two or more iterators.

## Installation
```bash
npm install @stdlib/math-iter-ops-multiply
```

Alternatively,

- To load the package in a website via a `script` tag without installation and bundlers, use the ES Module available on the `esm` branch (see README).
- If you are using Deno, visit the `deno` branch (see README for usage intructions).
- For use in Observable, or in browser/node environments, use the Universal Module Definition (UMD) build available on the `umd` branch (see RE
```

</details>

audit: sources {"lexical": {"rank": 5, "score": 0.4642373025417328}, "semantic": {"rank": 4, "score": 0.7542470097541862}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 24. [me08 · metadata] HTTP client library in C++

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: HTTP client libraries. Relevant: networking libraries with HTTP support. Marginal: HTTP servers. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**kaycxx/cli** — Typed command-line parsing with GNU-style flags, options, and positional parameters  
Language: C++ · licence: MIT · topics: argument-parser, argument-parsing, cli, cli-parser, cmake, command-line-parser, cpp, cpp-library, cpp23, gnu-style, kaycxx, no-dependencies, option-parser, positional-arguments, type-safe · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## kaycxx-cli
Typed command-line parsing with GNU-style flags, options, positional parameters, and nested subcommands.

[GitHub] | [API Documentation]

## Requirements
- C++23 compiler and standard library
- Exception support

## Build From Source
```sh
cmake --preset release
cmake --build --preset release
```

A shared library is built by default. For a static build:

```sh
cmake --preset release -D BUILD_SHARED_LIBS=OFF
cmake --build --preset release
```

## Install
```sh
cmake --install build/release --prefix /tmp/root
```

If no prefix is specified, CMake installs to `/usr/local` by default on Unix systems.

## Development
Run all tests:

```sh
cmake --preset debug
cmake --build --preset debug --target test
```

Generate API documentation with Doxygen:

```sh
cmake --build --preset debug --target apidoc
```

The generated HTML documentation is written to `build/debug/apidoc/html/index.html`.

## Usage
```cpp
#include <iostream>
#include <string>

#include <kaycxx/cli.hpp>

using namespace kaycxx::cli;

int main(int argc, char* argv[]) {
 auto example = app{"example", { .version = "1.0.0" }};

 auto help = example.flag("help", 'h', "Show help").action();
 auto version = example.flag("version", 'V', "Show version information").action();
 auto verbose = example.flag("verbose", 'v', "Enable verbose output");
 auto repetitions = example.option<int>("count", 'c', "COUNT", "Number of repetitions").default_value(1);
 auto input = example.parameter<std::string>("INPUT", "Input fil
```

</details>

audit: sources {"lexical": {"rank": 25, "score": 0.2951154112815857}, "semantic": {"rank": 15, "score": 0.684544941322355}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 25. [ty10 · typo] rust web framwork

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Same as te07: Highly relevant: web frameworks written in Rust; Relevant: Rust HTTP servers/routers; Marginal: Rust web apps.

**rustasea/livewire-starter-kit** — The RustaSea Livewire starter kit — askama server-rendered views + HTMX, generated with cargo rustasea new.  
Language: Rust · licence: MIT · topics: askama, framework, htmx, laravel-inspired, rust, starter-kit, template · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## About LivewireApp
LivewireApp is a RustaSea application — a web application framework for Rust with expressive, elegant syntax. The framework takes the pain out of development by easing common tasks used in many web projects, such as:

- Simple, fast routing engine.
- Powerful dependency injection container.
- Multiple back-ends for session and cache storage.
- Expressive, intuitive database ORM.
- Database agnostic schema migrations.
- Robust background job processing.
- Real-time event broadcasting.

This application was generated with:

```sh
cargo rustasea new livewire-app --variant livewire
```

The framework itself lives at `rustasea/framework` (analog `laravel/framework`).

## Prerequisites
The RustaSea framework crates are not yet published to crates.io. Until the first release, `cargo build` will not resolve the `rustasea = "0.1"` dependencies declared in `Cargo.toml`. For local development, point those dependencies at the framework repository with a `[patch.crates-io]` block:

```toml
[patch.crates-io]
rustasea = { git = "https://github.com/rustasea/framework.git" }
rustasea-view = { git = "https://github.com/rustasea/framework.git" }
rustasea-livewire = { git = "https://github.com/rustasea/framework.git" }
```

This kit is the Livewire variant (askama server-rendered views + HTMX, the RustaSea analog of Laravel Livewire) and can be regenerated with `cargo rustasea new <app> --variant livewire`.

Rust 1.88 or newer is required. Install the toolchain via rustup an
```

</details>

audit: sources {"semantic": {"rank": 20, "score": 0.7169415096114318}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 26. [am04 · ambiguous] lightweight server

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: small HTTP/web servers, lightweight application servers or game servers, minimal home servers. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**Lightning-AI/LitServe** — A minimal Python framework for building custom AI inference servers with full control over logic, batching, and scaling.  
Language: Python · licence: Apache-2.0 · topics: ai, api, artificial-intelligence, deep-learning, developer-tools, fastapi, rest-api, serving, web · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
Build custom inference servers in pure Python

 Define exactly how inference works for models, agents, RAG, or pipelines.

 Control batching, routing, streaming, and orchestration without MLOps glue or config files.

✅ Custom inference logic ✅ 2× faster than FastAPI ✅ Agents, RAG, pipelines, more
✅ Custom logic + control ✅ Any PyTorch model ✅ Self-host or managed
✅ Multi-GPU autoscaling ✅ Batching + streaming ✅ BYO model or vLLM
✅ No MLOps glue code ✅ Easy setup in Python ✅ Serverless support

 Quick start •
 Examples •
 Features •
 Performance •
 Hosting •
 Docs

## Why LitServe?
Most serving tools (vLLM, etc..) are built for a single model type and enforce rigid abstractions. They work well until you need custom logic, multiple models, agents, or non standard pipelines. LitServe lets you write your own inference engine in Python. You define how requests are handled, how models are loaded, how batching and routing work, and how outputs are produced. LitServe handles performance, concurrency, scaling, and deployment. Use LitServe to build inference APIs, agents, chatbots, RAG systems, MCP servers, or multi model pipelines.

Run it locally, self host anywhere, or deploy with one click on Lightning AI.

## Quick start
Install LitServe via pip (more options):

```bash
pip install litserve
```

Example 1: Toy inference pipeline with multiple models.
Example 2: Minimal agent to fetch the news (with OpenAI API).
(Advanced examples):

## Want the easiest way to host inference?
Over 
```

</details>

audit: sources {"semantic": {"rank": 1, "score": 0.7259714113422785}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 27. [te17 · tech_discovery] WebAssembly runtime

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: Wasm runtimes/VMs. Relevant: Wasm toolchains or embedding SDKs. Marginal: apps compiled to Wasm.

**wasm3/wasm3** — 🚀 A fast WebAssembly interpreter and the most universal WASM runtime  
Language: C · licence: MIT · topics: containers, cosmopolitan, devops, edge-computing, embedded, iot, sandbox, scripting, serverless, smart-contracts, virtual-machine, wasm, webassembly · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
> [!NOTE]
> I regret to inform the community that since my house was destroyed by russians who invaded my country, **Wasm3 will enter a minimal maintenance phase**. At this time, I am unable to continue the development of new features. However, I am committed to keeping the project alive and will actively review and merge incoming Pull Requests. I deeply appreciate your understanding and support during this difficult period. **Your contributions to Wasm3 are now more valuable than ever.**

## Wasm3
A fast WebAssembly interpreter and the most universal WASM runtime.
See **CoreMark 1.0** and **independent** benchmarks. Your mileage may vary.

## Motivation
**Why use a "slow interpreter" versus a "fast JIT"?**

In many situations, speed is not the main concern. Runtime executable size, memory usage, startup latency can be improved with the interpreter approach. Portability and security are much easier to achieve and maintain. Additionally, development impedance is much lower. A simple library like Wasm3 is easy to compile and integrate into an existing project. (Wasm3 builds in a just few seconds). Finally, on some platforms (i.e. iOS and WebAssembly itself) you can't generate executable code pages in runtime, so JIT is unavailable.

**Why would you want to run WASM on embedded devices?**

Wasm3 started as a research project and remains so by any means. Evaluating the engine in different environments is part of the research. Given that we have `Lua` `JS` `Python` `Lisp` ... runn
```

</details>

audit: sources {"lexical": {"rank": 30, "score": 0.21916300058364868}, "semantic": {"rank": 1, "score": 0.7699574005451497}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 28. [am04 · ambiguous] lightweight server

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: small HTTP/web servers, lightweight application servers or game servers, minimal home servers. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**DatenParty/Sherlock-Back** — Server is a somewhat misleading title. In this repository is the code for the technique behind DatenParty. Collecting the data, processing and providing it for our frontend apps.  
Language: Java · licence: MIT · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
(none)
```

</details>

audit: sources {"semantic": {"rank": 24, "score": 0.6679228347424944}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 29. [ki05 · known_item] the Jenkins role strategy plugin

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly jenkinsci/role-strategy-plugin. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**TabularisDB/tabularis-postgresql-plugin** — Full-featured PostgreSQL driver for Tabularis: browse schemas, tables, views, routines, and triggers; run queries with EXPLAIN plans; edit rows with type-aware binding for enums, JSON, arrays, UUIDs; generate DDL for tables, columns, indexes, and foreign keys.  
Language: Rust · licence: Apache-2.0 · topics: database, database-driver, plugin, postgres, postgresql, relational, rust, tabularis, tabularis-plugin · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## tabularis-postgresql-plugin
A PostgreSQL plugin for Tabularis,
the open-source database client.

This plugin connects Tabularis to PostgreSQL via a standalone Rust binary speaking
JSON-RPC 2.0 over stdio, replacing what was originally a built-in driver compiled
directly into the Tabularis application. It is byte-for-byte behaviorally
identical to that built-in driver, proven by an 82-test parity suite that runs
both drivers against the same live database and compares every response.

> **Requires Tabularis v0.20.0 or later.** This plugin relies on the plugin
> runtime introduced in that release; it will not load on earlier versions of
> Tabularis.

## Installation

## Manual Installation (alternative)
1. Download the latest release for your platform from the
 Releases page —
 look for the most recent `1.0.0-rc.N` tag (releases through `1.0.0-beta.10`
 shipped on the `beta` channel; new releases from `1.0.0-rc.1` onward ship
 on the `rc` channel — see Contributing: PR Titles & Versioning).
2. Extract the archive.
3. Copy `postgresql-plugin` (or `postgresql-plugin.exe` on Windows) and
 `.tabularium` into the Tabularis plugins directory:

 | OS | Plugins Directory |
 | --- | --- |
 | **Linux** | `~/.local/share/tabularis/plugins/postgresql/` |
 | **macOS** | `~/Library/Application Support/tabularis/plugins/postgresql/` |
 | **Windows** | `%APPDATA%\tabularis\plugins\postgresql\` |

4. Restart Tabularis.

## Building from Source

## Prerequisites
- Rust (edition 2021)
- `just`
```

</details>

audit: sources {"lexical": {"rank": 17, "score": 0.45802876353263855}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 30. [ty09 · typo] terminal ui for postgress

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Highly relevant: TUI clients/monitors for PostgreSQL. Relevant: Postgres CLIs. Marginal: GUI Postgres clients.

**fusor-rs/sql-bomb** — A SQL client written in HTML & Rust for the terminal  
Language: Rust · licence: MIT · topics: cli, client, database, flightsql, html, rust, terminal · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Query SQL. Watch the rows arrive.
sql-bomb is a database-agnostic terminal application for running SQL and streaming
results into a table. You can inspect complete cell values, reopen saved
connections, and return to queries from your local history or starred library.
The installed executable is named `boom`.

A client connects sql-bomb to a database server, and every client shares the same
editor, results table, saved connections, and query library. The
client reference lists the available clients and their settings.

The terminal interface is built with
Hypercmd and
Fusor.

**In development · v0.1** — See available clients and
status and known limitations.

Get started · Using sql-bomb ·
Clients · How it works · Status ·
Contributing

## Get started
sql-bomb runs in a terminal on macOS or Linux. To run queries, you need a running
database server and its address; the client reference lists the
connection types sql-bomb supports. sql-bomb connects to that server; it does not
start a database for you.

## Install with Cargo
Cargo is Rust's package manager, included when you install Rust through
rustup. After a sql-bomb release is published to crates.io,
you can install the `boom` executable with:

```sh
cargo install sql-bomb --locked
boom
```

`--locked` uses the dependency versions recorded in the release. Cargo installs
`boom` in `~/.cargo/bin` by default; that directory needs to be in your shell's PATH.

## Install a binary release
The shell installer downloads the late
```

</details>

audit: sources {"semantic": {"rank": 2, "score": 0.7039340801121753}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 31. [nl09 · nl_discovery] sanitize HAR files and logs to remove tokens and personal data

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: redacts secrets/PII from HAR or log files. Relevant: general log/PII redaction tools. Marginal: secret scanners that only detect.

**csv2db/csv2db** — The CSV to database command line loader  
Language: Python · licence: Apache-2.0 · topics: cli, command-line, command-line-tool, csv, csv-files, csv-import, csv2db, database, db2, etl, loader, mysql, oracle, postgresql, sqlserver · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
```
 ___ ____
 ___________ _|__ \ ____/ / /_
 / ___/ ___/ | / /_/ // __ / __ \
/ /__(__ )| |/ / __// /_/ / /_/ /
\___/____/ |___/____/\____/_____/

```

The CSV to database command line loader.

`csv2db` reads CSV files and loads them into a database.
Rather than having to go through the CSV data first and find out what columns and data types are present in the CSV files,
`csv2db` will read the header in each CSV file and automatically load data into the columns of the same name into the target table.
The case of the header column names will be preserved as present in the CSV file.
Spaces in the header column names are automatically replaced with `_` characters, for example, the column `station id`
in the CSV file will be interpreted as `station_id` column in the table.

This approach allows you to get data into the database first and worry about the data cleansing part later,
which is usually much easier once the data is in the database rather than in the CSV files.

`csv2db` is capable of scanning all CSV file headers at once and generate a `CREATE TABLE` statement with all the column names present.
This is particularly useful if the format of the CSV files has changed over time or because you want to load different CSV file types into the same database table.

## Installation
You can install `csv2db` either by installing it as a Python package,
which will automatically install all dependencies except the Db2 driver (as this one is still in Beta status)

```bash
$ python3 -
```

</details>

audit: sources {"lexical": {"rank": 19, "score": 0.5762974619865417}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 32. [ty09 · typo] terminal ui for postgress

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Highly relevant: TUI clients/monitors for PostgreSQL. Relevant: Postgres CLIs. Marginal: GUI Postgres clients.

**askable-ui/askable** — Two lines of code to give your LLM eyes. One attribute.  
Language: TypeScript · licence: MIT · topics: ai, ai-agents, copilot, developer-tools, django, frontend, llm, prompt-engineering, python, react, streamlit, svelte, ui, vue · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
askable-ui

 Give your LLM eyes. One attribute for humans, one protocol for agents.

 data-askable turns what the user is looking at into structured, real-time context — for every LLM SDK and every MCP client.

 What the AI receives  ·
 Quick start  ·
 MCP  ·
 How it works  ·
 Capture modes  ·
 Protocol  ·
 Packages  ·
 Docs  ·
 Live Demo

---

## What the AI receives
When a user clicks a KPI card in your dashboard, the AI gets this — automatically, with no extra code:

```
User is focused on: metric=net revenue retention, value=118%, delta=+6pp QoQ
Page: Analytics Dashboard · Q3 2024
Visible: pipeline coverage 3.9x, support backlog 24 tickets (−31%)
History: support backlog → pipeline coverage → net revenue retention
```

Not a screenshot. Not a stale system prompt. The real data the user sees, updated on every interaction.

---

## Quick start
```bash
npm install @askable-ui/react
```

```tsx
import { Askable, useAskable } from '@askable-ui/react';

function Dashboard({ metrics }) {
 const { promptContext } = useAskable();

 return (
 <>
 {metrics.map(m => (
 <Askable key={m.id} meta={{ metric: m.name, value: m.value, delta: m.delta }}>
 <MetricCard data={m} />
 </Askable>
 ))}

 {/* promptContext updates automatically as the user interacts */}
 <AIChat systemPrompt={`You are a helpful assistant.\n\n${promptContext}`} />
 </>
 );
}
```

`promptContext` is a plain string. Pass it to any LLM.

**Need a full runnable app?**

```bash
npm create @askable-ui/app my-app
cd my-app 
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.543825626373291}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 33. [am01 · ambiguous] go

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: the Go programming language (libraries/tools/learning resources), the board game Go. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**djsoftware1/keep-going** — A tiny command-line morale booster. Prints “Keep Going!” and exits successfully.  
Language: C++ · licence: MIT · topics: cli, cmake, command-line, cowsay, cplusplus, fun, keep-going, linux, macos, mit-license, morale, open-source, productivity, unix, windows · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## keep-going
A tiny command-line morale booster. Prints “Keep Going!” and exits successfully.

Project repo: keep-going

## Usage
```sh
$ keep-going
$ keep-going --random
```

A good addition to your .bashrc or motd.

For extra fun, combine with cowsay (optional):

```sh
$ keep-going | cowsay

$ keep-going -r | cowsay
```
```

</details>

audit: sources {"lexical": {"rank": 27, "score": 0.4230872392654419}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 34. [me03 · metadata] Python data validation library under a permissive license

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: data/schema validation libraries. Relevant: data quality or parsing libraries with validation. Marginal: form validation in web frameworks. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**IncepTools/python** — An opinionated application framework for Python services, on top of FastAPI: modules with enforced encapsulation, typed dependency injection, guards, interceptors, one response envelope, a tenant-scoped data layer, scheduling, locks, idempotency and a transactional outbox.  
Language: Python · licence: Apache-2.0 · topics: architecture, asgi, dependency-injection, fastapi, framework, microservices, modular-architecture, pydantic, python, web-framework · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## inceptools
**An opinionated application framework for Python services, on top of FastAPI.**

Modules, dependency injection, guards, interceptors, typed errors, one response
envelope, a scoped data layer, scheduling, caching, locks, idempotency and a
transactional outbox. A module system with real encapsulation, on top of
FastAPI, sharing its contracts with the Go edition.

Documentation ·
First steps ·
Examples ·
Roadmap ·
Changelog

## Why
FastAPI is excellent and deliberately unopinionated. That is the right default
for one service and the wrong one for the twentieth, because by then every team
has answered the same questions differently: where business logic lives, what
an error looks like on the wire, who applies the ownership filter on a query,
whether a scheduled job runs on one replica or all of them.

inceptools answers them once.

| | |
|---|---|
| **An ownership filter you cannot forget** | A scoped repository applies it and *refuses* a query with no account on the context. Remembering `.where(account_id == ...)` in every query fails silently — by returning another customer's rows. |
| **One response shape, one leak check** | Every reply goes through one funnel, so "did a driver error just reach a client" is checked once rather than at four hundred call sites. |
| **Routes as data** | A controller declares its routes. The same declaration mounts them, prints them, documents them — and lets a test assert that every mutating route has a guard. |
| **Boot-time failu
```

</details>

audit: sources {"semantic": {"rank": 1, "score": 0.695323446532388}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 35. [ty10 · typo] rust web framwork

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Same as te07: Highly relevant: web frameworks written in Rust; Relevant: Rust HTTP servers/routers; Marginal: Rust web apps.

**ZSeven-W/openpencil** — The world's first open-source AI-native vector design tool and the first to feature concurrent Agent Teams. Design-as-Code. Turn prompts into UI directly on the live canvas. A modern alternative to Pencil.  
Language: Rust · licence: MIT · topics: agent, agent-team, ai, claude, claude-code, codex, dsh-plugin, fimga, flutter, mcp, opencode, openpencil, pencil, react, react-native, rust, skill, ui, vibecoding, vibedesign · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
OpenPencil

 The world's first open-source AI-native vector design tool.

 Concurrent Agent Teams • Design-as-Code • Built-in MCP Server • Multi-model Intelligence

 English · 简体中文 · 繁體中文 · 日本語 · 한국어 · Français · Español · Deutsch · Português · Русский · हिन्दी · Türkçe · ไทย · Tiếng Việt · Bahasa Indonesia

Click the image to watch the demo video

## Why Rust
OpenPencil was rewritten from the ground up in **Rust** (#129). The rewrite is complete — the TypeScript + Electron editor was retired at `v0.7.5`, and the Rust workspace in this repo is the product: one native core that is dramatically smaller and faster, and runs on more platforms from a single codebase.

| | TypeScript + Electron (retired, `v0.7.5`) | Rust (today) |
| --------------------- | ---------------------------------------------- | ------------------------------------------------------------------- |
| **Desktop runtime** | Electron — bundles Chromium + Node.js | Native window (`winit` + GPU Skia), no browser engine |
| **Desktop footprint** | Full Chromium runtime per install | Single self-contained binary — **55.5 MB** |
| **Web payload** | JS + WASM bundle | **8.2 MB** wasm / **2.18 MB** gzip over the wire |
| **Rendering** | CanvasKit/Skia on web | One GPU-accelerated Skia backend on **every** target |
| **Memory** | JavaScript GC pauses | No GC — Rust ownership, predictable latency |
| **Codebase** | Web stack + Electron | One Rust workspace: editor · CLI · MCP · AI · codegen · Figma · Git |
| **Targets*
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.545270562171936}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 36. [nl19 · nl_discovery] provision cloud infrastructure from code

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: infrastructure-as-code frameworks/tools. Relevant: IaC modules/providers. Marginal: deployment scripts for one service.

**nimeshbuilds/cloudseed** — cloudseed — secure multi-cloud landing zones and a Kubernetes platform from one command: AWS, GCP, Azure and local VMware. Terraform + Ansible, hardened bastion, private EKS/GKE/AKS, Velero DR drills, chaos engineering, CIS/STIG scans, FIPS 140 mode, a web console, an MCP server and AI agents. Open-source.  
Language: Python · licence: Apache-2.0 · topics: ai-agents, ansible, aws, azure, bastion, chaos-engineering, devops, disaster-recovery, fips, gcp, infrastructure-as-code, kubernetes, landing-zone, mcp, multi-cloud, platform-engineering, security, terraform, velero, vmware · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
Secure landing zones and a production Kubernetes platform on AWS, Google Cloud, Azure and your laptop, from one command.

 Quick start ·
 19 scenarios ·
 Docs ·
 MCP server ·
 Discussions

---

Every cloud project starts with the same weeks of work: a VPC, private subnets, NAT, a bastion, audit logs and remote
state, then a Kubernetes cluster and a dozen add-ons. With cloudseed, **`cs setup` builds the landing zone and
`cs platform install` adds the platform**, on AWS, Google Cloud, Azure or VMware on your laptop, as plain Terraform
and Ansible that you own and can read.

- **Secure by default.** The bastion accepts SSH from your IP only. Workloads run in private subnets. Encryption, flow
 logs and the cloud's audit baseline are on from the start, and FIPS 140 mode is one flag.
- **Proven, not promised.** `cs dr test` backs up, deletes, restores and verifies a workload, then reports the restore
 time. Chaos suites and CIS / STIG scans end in PASS or FAIL.
- **Drive it your way.** Use the CLI, a local web console, an MCP server for Claude Code, Cursor, Codex or VS Code, or
 an AI agent that waits for your approval before it changes anything.
- **Assess architectural readiness.** `cs scan architecture` checks saved configuration and evidence against
 provider guidance, with production/lab policies and explicit unknowns. Use it from the CLI, console, MCP or skills.
 Well-Architected guide.

The CLI needs only Python 3.9+ and its standard library. No telemetry. Apache-2.0.

## Wh
```

</details>

audit: sources {"lexical": {"rank": 14, "score": 0.4478752613067627}, "semantic": {"rank": 2, "score": 0.7329022584418621}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 37. [co08 · contribution] how to build from source and run the tests for a C++ graphics plugin

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**jenkinsci/gradle-plugin** — Jenkins gradle plugin  
Language: Java · licence: MIT · topics: jenkins, jenkins-gradle-plugin · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
:imagesdir: plugin/images
:thumbnail: width=80%,align="center"

= Jenkins Gradle Plugin

image:https://img.shields.io/jenkins/plugin/v/gradle.svg[Jenkins Plugin,link=https://plugins.jenkins.io/gradle]
image:https://img.shields.io/github/release/jenkinsci/gradle-plugin.svg?label=changelog[link="https://github.com/jenkinsci/gradle-plugin/releases/latest"]
image:https://img.shields.io/jenkins/plugin/i/gradle.svg?color=blue[Jenkins Plugin Installs,link=https://plugins.jenkins.io/gradle]

== Description

This plugin adds http://www.gradle.org/[Gradle] Support to Jenkins.
http://www.gradle.org/[Gradle] is managed as another tool inside Jenkins (the same way as Ant or Maven), including support for automatic installation and a new build step is provided to execute Gradle tasks.

It also detects any https://gradle.com/build-scans/[Develocity] Build Scan publications to provide an enhanced job summary for each Gradle or Maven build invocation that occurred during the job.

You can have the https://docs.gradle.com/enterprise/gradle-plugin/[Develocity Gradle plugin] and the https://docs.gradle.com/enterprise/maven-extension/[Develocity Maven extension] automatically injected into your Gradle and Maven builds.
See <> for more details.

== Configuration

Gradle configuration is performed in the *Configure System* (before Jenkins 2.0) or *Global Tool Configuration* (starting in Jenkins 2.0).
In both cases these options reside in the *Manage Jenkins* section.

In the *Gradle* section provide
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.7223673462867737}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 38. [ty09 · typo] terminal ui for postgress

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Highly relevant: TUI clients/monitors for PostgreSQL. Relevant: Postgres CLIs. Marginal: GUI Postgres clients.

**tablecli/tablecli** — Fast, portable terminal UI for browsing databases (SQLite, Postgres, DuckDB, MySQL, ...) - Rust + ratatui  
Language: Rust · licence: Apache-2.0 · topics: cli, clickhouse, database, duckdb, dynamodb, embedded, mariadb, mysql, postgre, postgres, postgresql, ratatui, rust, server, sqlite, ssh, terminal, terminal-ui · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
tablecli

 A fast, light terminal UI for databases. One portable binary.

 install · quick start · usage & keys · benchmarks · comparison · changelog

---

> **Status:** 0.2.2, for macOS and Linux (Windows is a preview).
> Everything is tested against real servers. Since 0.1.0 the settings
> files and the plugin protocol stay compatible.

## Why tablecli?
Harlequin showed how good a SQL IDE in the terminal
can be, and tablecli owes it a lot. tablecli exists for one reason:
**nothing to install first**. It's a single binary (about 15 MB, no Python,
no runtime, no virtualenv) that starts instantly and runs the same on a
laptop, a server over SSH or a minimal container. Download it, point it at
a database, a folder of Parquet files or an S3 bucket, and go.

- 🪶 **Light on memory.** Written in Rust; results stream into a virtualised
 grid, so a big query won't eat your RAM. Benchmarks,
 and how it compares with other terminal tools.
- ⌨️ **Keyboard first, mouse friendly.** `:` for every command, `?` for every
 key; click, scroll and resize anything.

## Install
macOS and Linux:

```sh
# Homebrew
brew install tablecli/tap/tablecli
# or the installer script
curl --proto '=https' --tlsv1.2 -LsSf https://github.com/tablecli/tablecli/releases/latest/download/tablecli-installer.sh | sh
# or Nix
nix run github:tablecli/tablecli
```

Or download an archive for macOS (Apple silicon, Intel) or Linux (x86_64,
arm64) from the releases page
and keep `tablecli` and `tablecli-duckdb` side by si
```

</details>

audit: sources {"semantic": {"rank": 1, "score": 0.7242999672889915}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 39. [nl09 · nl_discovery] sanitize HAR files and logs to remove tokens and personal data

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: redacts secrets/PII from HAR or log files. Relevant: general log/PII redaction tools. Marginal: secret scanners that only detect.

**scribe-org/Scribe-Data** — Wikidata and Wiktionary language data extraction  
Language: Python · licence: GPL-3.0 · topics: cli, data, data-pipeline, database, dictionary, education, emoji, etl, grammar, hacktoberfest, language, language-learning, learning, open-source, python, sparql, translation, translator, wikidata, wikipedia · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Wikidata and Wiktionary language data extraction
**Scribe-Data** is a command-line interface (CLI) for extracting and formatting language data from Wikidata, Wiktionary and Unicode for Scribe applications. Written in a way that other projects can adopt it for their language data needs, Scribe-Data helps users list, download, manage, convert, and filter language data directly from the terminal.

> [!NOTE]\
> The contributing section has information for those interested, with the articles and presentations in featured by also being good resources for learning more about Scribe.

Scribe applications are available on iOS, Android (WIP) and Desktop (planned).

Check out Scribe-Data's architecture diagram for an overview of the data process. Also see and Scribe's architecture diagram to learn about our organization including our applications, services and processes. It depicts the projects that Scribe is developing as well as the relationships between them and the external systems with which they interact. Also check out the Wikidata and Scribe Guide for an overview of Wikidata and getting language data from it.

## Installation
Scribe-Data is available for installation via uv (recommended) or pip.

## For Development Build
```bash
git clone https://github.com/scribe-org/Scribe-Data.git # or ideally your fork
cd Scribe-Data

# With uv (recommended):
uv sync --all-groups # install all dependencies
source .venv/bin/activate # activate venv (macOS/Linux)
# .venv\Scripts\activate # 
```

</details>

audit: sources {"lexical": {"rank": 3, "score": 0.6717509031295776}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 40. [ki10 · known_item] stdlib numerical library for javascript

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly stdlib-js/stdlib. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**stdlib-js/stdlib** — ✨ The fundamental numerical library for JavaScript and TypeScript. ✨ ⭐️ Star to support our work!  
Language: JavaScript · licence: Apache-2.0 · topics: javascript, js, library, math, mathematics, node, node-js, nodejs, numerical, numerical-computing, science, scientific, scientific-computing, standard, statistics, stats, stdlib, typescript, utilities, utils · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
* * *

We believe in a future in which the web is a preferred environment for numerical computation. To help realize this future, we've built stdlib.

stdlib (/ˈstændərd lɪb/ "standard lib") is a standard library with an emphasis on numerical and scientific computation, written in JavaScript (and C) for execution in browsers and in Node.js. The library provides a collection of robust, high performance libraries for mathematics, statistics, data processing, streams, and more and includes many of the utilities you would expect from a standard library.

What sets stdlib apart is its fully decomposable architecture, which allows you to swap out and mix and match APIs and functionality to cater to your exact preferences and use cases.

When you use stdlib, you can be confident that you are using the most thorough, rigorous, well-written, studied, documented, tested, measured, and high-quality code available.

Want to join us in bringing numerical computing to the web? **Start by starring the project.** :star2:

Explore this GitHub repository for stdlib's source code and documentation. For guidance on developing stdlib, refer to the development guide.

Thank you for being a part of our community! Your support is invaluable to us!

## Resources
- **Installation**
- **Homepage**
- **Documentation**
- **Source code**
- **Code coverage**
- **FAQ**

## Installation
To accommodate various use cases, stdlib can be used in multiple ways. The preferred method of use depends on your individu
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.6368535757064819}, "semantic": {"rank": 1, "score": 0.8056306474649363}, "known_item": {"rank": null, "score": null}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 41. [am01 · ambiguous] go

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: the Go programming language (libraries/tools/learning resources), the board game Go. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**usejinn/jinn-go** — Jinn's Go SDK: go get usejinn.com/go  
Language: Go · licence: MIT · topics: ai-agents, go, jinn, sdk · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Jinn Go SDK
The Go client for the Jinn API. A Jinn function says what a run is: the disk it boots, its setup, its size and, if you want one, an agent. A run with an agent takes a prompt and a folder and gives back the files you asked for. A run without one is a VM you drive with commands, and it can save its disk as an image for the next run.

It has no dependencies outside the standard library. The command-line tool is jinn-cli.

## Install
```sh
go get usejinn.com/go
```

## Authenticate
An account owner makes an API key at app.usejinn.com under **Account**. Pass it to `New`:

```go
import jinn "usejinn.com/go"

c := jinn.New(os.Getenv("JINN_KEY"))
```

## Run a function
```go
ctx := context.Background()

// Upload the input folder. It arrives in the run as /workspace/in.
in, err := c.UploadFolder(ctx, "./ticket")
if err != nil {
 log.Fatal(err)
}

run, err := c.StartRun(ctx, "fnc_5d2a91c07e4b38f6a1d0c2e9", jinn.RunRequest{
 Prompt: "Answer this ticket.",
 Input: in,
 ExternalReference: "ticket-4812",
})
if err != nil {
 log.Fatal(err)
}

run, err = c.Wait(ctx, run.ID) // reads the run every 5 seconds
if err != nil {
 log.Fatal(err)
}
if run.State != jinn.Succeeded {
 log.Fatalf("%s: %s", run.Failure, run.Detail)
}
err = c.DownloadOutput(ctx, run, "./result") // checks the SHA-256, then unpacks the .tar.gz
```

## Get the result by webhook
Start the run with a `Webhook` address. Jinn posts its events there: `run.running`, `run.maintenance`, `run.succeeded`, `run.failed` 
```

</details>

audit: sources {"semantic": {"rank": 2, "score": 0.7280620388836768}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 42. [am04 · ambiguous] lightweight server

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: small HTTP/web servers, lightweight application servers or game servers, minimal home servers. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**drumee/server-team** — Drumee workspace back-end — identity, filesystem, sharing, chat and meetings  
Language: JavaScript · licence: AGPL-3.0 · topics: agpl, api, backend, collaboration, drumee, nodejs, self-hosted, websocket · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Requirements
Drumee's back-end expects the surrounding infrastructure (MariaDB, Redis,
nginx, the meta filesystem) to exist. The supported way to get that on a
developer machine, follow the
getting-started guides; the build and
deployment source lives in drumee/debian.

## Development
```console
npm install
npm run setup # writes the development environment config into ./devel/
npm run dev # starts the development server
```

Configuration is read from `/etc/drumee/conf.d/drumee.json`, with optional
per-endpoint overrides in `/etc/drumee/conf.d/<endpoint>/myDrumee.json`.
`configs.js` handles loading and argument parsing, including `--restPort`
(default `24000`) and `--pushPort` (default `23000`).

```console
npm run deploy # production build and deploy
```

## Contributing
See the org CONTRIBUTING guide.
Questions: Discussions.

## What it is
A Node.js back-end that runs inside the Drumee environment alongside MariaDB,
Redis and the shared meta filesystem. It exposes two HTTP servers:

| Server | Entry point | Default port | Role |
|---|---|---|---|
| **Push** | `index.js` | `23000` | Serves the application loader and holds the client WebSocket for real-time messaging |
| **Service** | `service.js` | `24000` | REST-style API that dispatches requests to service workers through ACL routing |

Drumee renders entirely on the client, so this server never produces HTML for
the workspace UI — it serves the loader and answers the API.

## Layout
| Path | What it holds |
|---|---|

```

</details>

audit: sources {"fuzzy_name": {"rank": 1, "score": 0.3181818127632141}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 43. [nl09 · nl_discovery] sanitize HAR files and logs to remove tokens and personal data

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: redacts secrets/PII from HAR or log files. Relevant: general log/PII redaction tools. Marginal: secret scanners that only detect.

**cleanroom-ai/screenshot-redactor** — Hide API keys, passwords, PII, faces & QR codes in screenshots — 100% in your browser. Live demo on Hugging Face.  
Language: JavaScript · licence: Apache-2.0 · topics: anonymization, data-privacy, gdpr, huggingface, in-browser, ocr, onnx, pii, pii-detection, privacy, redaction, screenshot, secrets-detection, security, transformers-js, webassembly · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## 🕶️ Screenshot Redactor
**Hide API keys, passwords, emails, phone numbers, card numbers, SSNs, IPs, names, addresses, faces
and QR codes in a screenshot before you share it. Everything runs on your device; the image is never uploaded.**

👉 **Try it: huggingface.co/spaces/cleanroom-ai/pii-privacy-redaction**

| Before | After (one click) |
|---|---|
| | |

*All data in these images is fake.*

## Why
Screenshots end up in bug reports, Slack threads, docs and social posts, and they routinely leak
`.env` secrets, customer emails and home addresses. Hiding them by hand is slow and easy to get
wrong, and most "AI redaction" tools ask you to upload the very image you're trying to protect.
This one runs the AI models in the browser tab instead.

## Features
- **Finds** secrets (OpenAI/Anthropic, AWS, GitHub, Stripe, Slack, Google, Hugging Face keys, JWTs,
 bearer tokens, `PASSWORD=…`, passwords inside DB URLs, private keys, unlabeled high-entropy tokens),
 emails and phone numbers, credit cards (Luhn), IBANs (mod-97), SSNs, passports, IPv4/IPv6/MAC,
 names, street addresses, faces, QR codes and barcodes, plus any custom words you add.
- **Covers only the value**: `OPENAI_API_KEY=` stays readable and the key doesn't, because each
 character's position comes from the OCR model's CTC timesteps.
- **Review and edit**: untick false positives, or drag a box over anything that was missed.
- **Black box, pixelate or blur.** It warns that blur and pixelation aren't safe for text.
- **Clean 
```

</details>

audit: sources {"semantic": {"rank": 3, "score": 0.6782239343599977}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 44. [te17 · tech_discovery] WebAssembly runtime

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: Wasm runtimes/VMs. Relevant: Wasm toolchains or embedding SDKs. Marginal: apps compiled to Wasm.

**pocket-nexus/pocketjs** — Bringing modern JavaScript UI everywhere: an open-source native UI runtime with SolidJS built in by default and an open Adapter SDK for bringing modern JavaScript frameworks to devices of all shapes, sizes, and capabilities.  
Language: TypeScript · licence: MIT · topics: embedded-ui, flexbox, frontend, homebrew, javascript, jsx, microts, native-ui, nintendo-3ds, pocket3d, ps-vita, psp, quickjs, rust, solidjs, tailwindcss, typescript, vue, vue-vapor, webassembly · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
PocketJS

**Bringing modern JavaScript UI everywhere.** PocketJS is an open-source native
UI runtime that brings modern JavaScript frameworks to devices of all shapes,
sizes, and capabilities. Build with a compact native engine, then add adaptive
components and themes with PocketUI.

Website ·
Playground ·
AX333 Benchmark ·
Documentation ·
Blog ·
Changelog ·
Discord ·
X

Applications default to TypeScript with **SolidJS**, while external framework
adapters (Vue Vapor, Octane, Svelte 5, React 19, Effect UI, Angular) target the
same native tree through `@pocketjs/framework/adapter`. A QuickJS guest runs the
application, and a Rust core performs flexbox layout and draws every pixel **in
one thread inside one process**. There is **no DOM, no CSS engine and no
WebView**. PocketJS is a Pocket Nexus project.

The PocketUI gallery (`apps/pocketui`) in its four themes,
switched while it ran: the text in the field was typed once. On a PSP the
gallery is a **213 KB** bundle and draws a frame in 16.7 ms.

## In this repository
Beside the PocketJS runtime, this repository holds the technology that Pocket
projects build on:

| | What it is | Entry point |
| --- | --- | --- |
| **PocketJS** | The application runtime: TypeScript components, a QuickJS guest and a Rust core that lays out and draws every pixel | This README · pocketjs.dev |
| **PocketUI** | `@pocketjs/framework/ui`: adaptive components for Solid applications, and four themes (Pocket, Classic 98, XP, Aqua) that switch under a ru
```

</details>

audit: sources {"semantic": {"rank": 16, "score": 0.682502769753915}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 45. [te07 · tech_discovery] web framework in Rust

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: HTTP/web frameworks written in Rust. Relevant: Rust HTTP servers/routers. Marginal: web apps built with Rust.

**casdoor/casdoor-rust-example** — The example code for Casdoor Rust SDK + React frontend  
Language: Rust · licence: Apache-2.0 · topics: auth, authn, casdoor, example, oauth, oidc, react, rust, sdk, sso · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Quick start
You need Rust (stable) and Node.js 20.19+ with Yarn. The repo is configured for the Casdoor demo site door.casdoor.com, so it runs without any setup:

```shell
git clone https://github.com/casdoor/casdoor-rust-example
cd casdoor-rust-example
cd web && yarn install && yarn build && cd ..
cargo run
```

Open http://localhost:8080 and click **Sign in**.

## Develop the frontend
`yarn dev` serves the React app at http://localhost:5173 with hot reload, and forwards `/api` and `/callback` to the Rust server. Start the server with the callback URL of the dev server, and add that URL to the application's Redirect URLs in Casdoor:

```shell
ROCKET_REDIRECT_URI=http://localhost:5173/callback cargo run
```

```shell
cd web
yarn dev
```

## Casdoor Rust Example
An example web app that uses Casdoor for sign-in and authorization through casdoor-rust-sdk. It shows how to:

- sign users in and up with Casdoor (OAuth 2.0 authorization code flow) and keep them in a session
- list, add and delete the users of an organization
- manage domains (tenants) and check a user's rights in a domain (RBAC with domains)

The backend is a Rocket server in `src/`, the frontend is a React app in `web/`. The server also serves the built React app, so everything runs on one port: http://localhost:8080.

## Use your own Casdoor
1. Install Casdoor and sign in as admin.
2. Create an organization and an application in it. Add `http://localhost:8080/callback` to the application's **Redirect URLs**.
3.
```

</details>

audit: sources {"lexical": {"rank": 30, "score": 0.3784983456134796}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 46. [me08 · metadata] HTTP client library in C++

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: HTTP client libraries. Relevant: networking libraries with HTTP support. Marginal: HTTP servers. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**cjmworks/cxx-json-codegen** — Build-time metadata compiler for Modern C++ with a first-party nlohmann/json backend.  
Language: C++ · licence: MIT · topics: build-tools, c-plus-plus, cmake, code-generation, compiler, cpp, json, metadata, modern-cpp, nlohmann-json, serialization, source-generation · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## CJM
> Build-time Metadata Compiler for Modern C++

**CJM** is a build-time metadata compiler for Modern C++.

It extracts source-level metadata from ordinary C++ declarations, builds a
stable Metadata IR, and generates backend-specific build artifacts.

The first official C++ backend generates `nlohmann/json` integration from
Go-style field metadata. CJM can also emit JSON Schema artifacts for the
supported Metadata IR surface.

Instead of writing repetitive integration code or relying on macros and runtime
reflection, CJM generates ordinary C++ code while keeping your source files
valid, standard C++.

CJM keeps your C++ models as the source of truth. It generates the JSON integration around them, not the models themselves.

> **Standard C++ in. Standard C++ out.**

CJM targets **strongly typed, structured, modelable JSON**. It intentionally
does not try to support arbitrary dynamic JSON documents or arbitrary C++
object graphs.
Dynamic inputs should be validated and normalized by user code into concrete
C++ model types before CJM-generated integration is used.

---

## Why CJM?
Modern C++ still lacks a simple and ergonomic way to associate metadata with user-defined types.

Other languages provide elegant solutions:

- **Go** → Struct Tags
- **Rust** → Derive Macros
- **C#** → Attributes
- **Java** → Annotations

C++ developers often have to choose between:

- intrusive macros
- handwritten serialization code
- runtime reflection libraries
- compiler-specific extensions

```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.5332257747650146}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 47. [te17 · tech_discovery] WebAssembly runtime

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: Wasm runtimes/VMs. Relevant: Wasm toolchains or embedding SDKs. Marginal: apps compiled to Wasm.

**quantarahq/quantara-toolkit** — Quantara Toolkit — future developer tooling (CLI, runtime) for the Quantara Soroban developer infrastructure platform  
Language: Go · licence: MIT · topics: cli, developer-tools, golang, open-source, quantara, roadmap, soroban, stellar · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## quantara-toolkit
Future developer tooling for **Quantara** — an open-source developer infrastructure
platform for the Soroban smart contract ecosystem.

> **Status: Milestone 1 (read-only CLI) in progress.** The `runtime/` piece is still
> a placeholder, and the CLI's write operations (`deploy`) aren't built yet — see
> ROADMAP.md. But `cli/` now has a real, working `quantara init` /
> `projects list` / `projects get` / `logs`, built against
> quantarahq/quantara-core's REST API
> the same way quantarahq/quantara-web
> is.

Part of the Quantara project:

| Repo | What it is |
|---|---|
| quantara-core | Backend API + Soroban contract — the working MVP |
| quantara-web | Next.js dashboard — the working MVP |
| **quantara-toolkit** (this repo) | Read-only CLI in progress; runtime still a placeholder |

---

## Why this repo exists
The Quantara MVP (`quantara-core` + `quantara-web`) demonstrates the core developer
workflow — create a project, deploy, inspect the contract registry — through a web
dashboard talking to a REST API. That's a deliberate, narrow scope: per the
project's own philosophy, *"build a complete but minimal developer workflow instead
of incomplete versions of every possible feature."*

A CLI and an execution runtime are natural next steps once that foundation is
validated — building them speculatively, before the API they'd depend on has proven
itself, would be exactly the kind of premature, half-built feature sprawl the MVP
philosophy exists to avoid. The 
```

</details>

audit: sources {"lexical": {"rank": 29, "score": 0.22489947080612183}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 48. [me08 · metadata] HTTP client library in C++

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: HTTP client libraries. Relevant: networking libraries with HTTP support. Marginal: HTTP servers. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**alibaba/PhotonLibOS** — Probably the fastest coroutine lib in the world!  
Language: C++ · licence: Apache-2.0 · topics: async-io, coroutine, cpp, fs-library, http, iouring, libos, net-library, rpc · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Introduction
Photon is a C++ library designed to augment the operating system in terms of
high-performance concurrent I/O programming. Photon is collected from Alibaba
Cloud Storage team's internal code base. It has been extensively tested and
used in production, and is the same code they depend on in their daily lives.

Photon features a highly efficient user-space threading model, implemented as
coroutines with multi-core CPU support, driven by a variety of asynchronous
event engines such as ```epoll```, ```io_uring```, and ```kqueue```, etc.
These event engines are abstracted behind a lightweight, unified interface.

Built on this foundation, Photon provides a comprehensive set of high-level
abstractions for networking and file I/O operations, leveraging both kernel-based
system calls and high-performance user-space frameworks like DPDK and SPDK.

Furthermore, Photon includes entirely new, ground-up implementations of key
distributed system components, including RPC, HTTP client and server, and
Redis client, etc., delivering significantly higher performance and efficiency
compared to existing solutions. The architecture of Photon is illustrated below:

Photon is well-suited for developing any I/O-intensive applications,
including those involving disk I/O and/or network I/O.

* **Performance** Photon can switch to a thread in just a few nanoseconds;
 this action corresponds to callback in a typical asynchronous framework.
 The cost of creating a new thread is primarily a
```

</details>

audit: sources {"lexical": {"rank": 23, "score": 0.30116692185401917}, "semantic": {"rank": 16, "score": 0.6841983497213081}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 49. [ty09 · typo] terminal ui for postgress

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Highly relevant: TUI clients/monitors for PostgreSQL. Relevant: Postgres CLIs. Marginal: GUI Postgres clients.

**maryoku-ui/maryoku-ui** — use UI like [máꜜryòkù]  
Language: JavaScript · licence: MIT · topics: angular, chakra, component, expo, js, jss, maryoku, miniprogram, react, react-native, svelte, tailwind, taro, ts, typescript, ui, ui-components, vue, web, zag · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
English | 简体中文

maryoku-ui

Web first UI Library. Hope it can provide users with a steady stream of Magic(máꜜryòkù)

Vertrag ! Ein neuer Nage ! Ein neues Gesetz!

## 🍻 Platform
Angular

 Preact

 Qwik

 React

 Solid

 Svelte

 Vue

 Web Comps.

## 👨🔧 Quick Start
- **npm**

```bash
$ npm i @maryoku-ui/{{target}}
```

- **yarn**

```bash
$ yarn add @maryoku-ui/{{target}}
```

- **pnpm**

```bash
$ pnpm add @maryoku-ui/{{target}}
```

## 👻 Contribute
We use **pnpm** manage our project, make sure u version **>= 7.x**

Guid of contribute

compile UI Library

```bash
$ pnpm run build
```

preview document

```bash
$ pnpm run doc:dev
```

stage of discussion

## ⌨️ Document
To learn more about **maryoku-ui**, check official document

> Also, we provide some backup list for document, check more sites to have a try
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.5064641833305359}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 50. [co13 · contribution] Java library accepting first-time contributors

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**masesgroup/JCOReflector** — .NET wrapper generator for Java™ — reflects any .NET assembly into JARs, enabling Java/Scala/Kotlin/Clojure/... applications to call .NET APIs directly  
Language: Java · licence: MIT · topics: assembly, bridge, class, clojure, clr, csharp, dotnet, framework, jar, java, jcobridge, jvm, jvm-enabled-language, kotlin, netcore, reflection, scala, windows, windows-forms, wpf · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## JCOReflector (a .NET Java™ wrapper)
JCOReflector is a comprehensive suite of libraries and tools to use Java™/JVM™ APIs (Java, Scala, Kotlin, Clojure, ...) and .NET side-by-side.

## Why JCOReflector?
**Access .NET from Any Java Version (8 through 25)**

JCOReflector enables Java applications—including **legacy Java 8 systems**—to call .NET libraries and frameworks directly:
```java
// Java 8 application calling .NET
import system.Console;
import microsoft.ml.*;

public class LegacyApp {
 public static void main(String[] args) {
 // Call .NET ML.NET from Java 8!
 var mlContext = new MLContext();
 var prediction = model.predict(data);

 Console.WriteLine("Prediction: " + prediction);
 }
}
```

**Key Benefits:**
- ✅ **Java 8+ Compatible** - Works with Java 8 through Java 25
- ✅ **No .NET Code Changes** - Generated wrappers for any .NET assembly
- ✅ **Legacy Modernization** - Add ML.NET, Azure SDKs to Java 8 apps
- ✅ **Gradual Migration** - Keep Java 8, modernize capabilities

> **Use Case:** Call modern .NET libraries (ML.NET, Azure SDK, etc.) from existing Java 8 applications without upgrading Java runtime.

## 🟢 Current Public Supported Maven Artifacts
| Target | Commercial users | Downloads | Maven Central | Javadoc |
|:--|:--:|:--:|:--:|:--:|
| **.NET Framework 4.6.2+** | | | | |
| **.NET 10** | | | | |
| **.NET 11** | | | | |

## 🟡 Deprecated Maven Artifacts with Extended Support
| Target | Commercial users | Downloads | Maven Central | Javadoc |
|:--|:--:|:--:|:--:|:--
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.5519260764122009}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 51. [te07 · tech_discovery] web framework in Rust

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: HTTP/web frameworks written in Rust. Relevant: Rust HTTP servers/routers. Marginal: web apps built with Rust.

**jmix-framework/jmix** — Jmix framework  
Language: Java · licence: Apache-2.0 · topics: enterprise, framework, java, jmix · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
A Full-Stack Framework for Business Applications

 Website

 |

 Live Demo

 |

 Documentation

## Description
Jmix is a high-level full-stack framework for enterprise web applications. It comes with advanced tooling and a rich set of functional modules. You can plug in advanced system functionality like complex data access control and audit as well as business functionality like reporting or BPM with just a few lines of code.

Jmix is based on Spring Boot, which means that you can use a lot of third-party libraries and frameworks with minimal configuration, in addition to the functionality provided by Jmix.

## Building From Source
- Clone the repository:

 ```bash
 git clone https://github.com/jmix-framework/jmix.git
 ```

- Install JDK 21.

- Build and publish the framework modules to the local Maven:

 ```bash
 cd jmix
 ./gradlew publishToMavenLocal
 ```

- If Maven Central is unreachable or answers `429 Too Many Requests`, pass a mirror of it with `-PmavenCentralMirror=<url>` or the `MAVEN_CENTRAL_MIRROR` environment variable, for example:

 ```bash
 ./gradlew publishToMavenLocal -PmavenCentralMirror=https://maven-central-eu.storage-download.googleapis.com/maven2/
 ```

- If you want to build Gradle plugins or Studio templates, execute `./gradlew publishToMavenLocal` in the respective directories:

 - `jmix-gradle-plugin` - a Gradle plugin for building Jmix applications.
 - `jmix-build` - an internal Gradle plugin which encapsulates the framework build logic. It's not us
```

</details>

audit: sources {"fuzzy_name": {"rank": 5, "score": 0.37037035822868347}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 52. [ki05 · known_item] the Jenkins role strategy plugin

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly jenkinsci/role-strategy-plugin. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**noderings/backstage-plugins** — Backstage plugins for NodeRings: show servers on entity pages and create them from Software Templates  
Language: TypeScript · licence: Apache-2.0 · topics: backstage, backstage-plugin, dns, infrastructure, internal-developer-portal, noderings, platform-engineering, scaffolder, typescript, vps · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## NodeRings plugins for Backstage
Backstage plugins for NodeRings. Platform teams
that run Backstage as their developer portal and host servers on NodeRings can:

- **see** the NodeRings virtual machines (Compute Instances) of a catalog entity on its page:
 status, location, provider, plan, size, IP addresses, tags and snapshots, plus the records of
 a NodeRings DNS zone;
- **create and delete** servers and DNS records from Software Templates, with the scaffolder's
 review step, dry run and task log;
- optionally **start, stop and restart** servers from the entity page, behind a Backstage
 permission and a config switch that is off by default.

The plugins use the new frontend system and the new backend system, and call the NodeRings API
only through the official `noderings` SDK. The
NodeRings token stays in the Backstage backend.

| Entity card | Power action with confirmation |
| ------------------------------------------------ | ----------------------------------------------------- |
| | |

## Install
The packages target Backstage 1.57 and later, with the new frontend and backend systems.

```bash
# frontend (packages/app; feature discovery picks it up)
yarn --cwd packages/app add @noderings/backstage-plugin-noderings
# backend
yarn --cwd packages/backend add @noderings/backstage-plugin-noderings-backend @noderings/backstage-plugin-scaffolder-backend-module-noderings
```

Apps created with `@backstage/create-app` 0.9 or later set `npmMinimalAgeGate: 3d` in
`.yarnrc.yml`, 
```

</details>

audit: sources {"lexical": {"rank": 30, "score": 0.42332541942596436}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 53. [me03 · metadata] Python data validation library under a permissive license

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: data/schema validation libraries. Relevant: data quality or parsing libraries with validation. Marginal: form validation in web frameworks. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**NCI-GDC/gdcdatamodel2** — (no description)  
Language: Python · licence: Apache-2.0 · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Welcome to gdcdatamodel2
> [!NOTE]
> The code in this repository has been made public as-is for informational purposes. The repository may use private resources for the building and execution of the code. For example, private registries may be used for dependency resolution.
>
> The documentation may refer to restricted URLs.

Repo to keep information about the GDC data model design.

## Requirements
- Python >= 3.10

## Testing
> At this time the dependencies: gdcdictionary and psqlgraph will have to be independenty assembled as they are not available for download from the public pypi repository.

## Prerequistes
- Python >= 3.9 environment
- `tox` installed e.g., `pip install tox`
```

</details>

audit: sources {"semantic": {"rank": 17, "score": 0.6572970151901292}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 54. [co13 · contribution] Java library accepting first-time contributors

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**Compiler-CampusMinden/Mini-Python-Builder** — Mini-Python Builder (Backend)  
Language: Java · licence: MIT · topics: backend, code-generation, compiler, hacktoberfest, open-educational-resources, teaching-materials · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Overview
This repository provides

1. the language definition for **[Mini Python]**, and
2. a **Java-based [builder]**, and
3. a compatible **[C runtime environment]**.

The builder emits C code via API calls (analogous to LLVM): To generate C code for a Mini
Python program, you call the builder functions while traversing the AST. This generated
code can be compiled into an executable application using a standard C compiler and the
C runtime environment provided here.

For details please refer to the [documentation].

## Mini-Python Builder (Backend)

## Contributing
Questions, bug reports and feature requests are very welcome.

Please check first whether your request has already been addressed in other (open or closed)
topics. Feel free to reopen closed issues if necessary.

---

## Required software
To work with the builder, you need **Java**. The actual release does not really matter
(Java 9 and newer should work), however [JDK 21 LTS] is recommended.

To compile the generated C code, you need **[make]** and a **C compiler** (e.g. [gcc] or
[clang]).

You also need a POSIX-compatible operating system. For details see
_[Verwendung des generierten C-Codes im Mini-Python-CBuilder]_.
```

</details>

audit: sources {"semantic": {"rank": 1, "score": 0.7033993425011356}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 55. [me03 · metadata] Python data validation library under a permissive license

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: data/schema validation libraries. Relevant: data quality or parsing libraries with validation. Marginal: form validation in web frameworks. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**dooservice/kernel** — A kernel for modular FastAPI services: modules, their configuration, events, database and migrations  
Language: Python · licence: Apache-2.0 · topics: async, fastapi, framework, modular-monolith, python, tortoise-orm · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## dooservice-kernel
An async kernel for modular FastAPI services. It was the core of the
dooservice orchestrator, where it runs some twenty modules in
production, and it is now a package of its own so that other services start from the same
base.

The kernel knows nothing about any feature. Every feature is a **module** that declares
what it contributes; the application that puts modules together describes itself in a
**profile**; and what the application cannot work without, a message bus or a queue, is a
**boundary** the kernel opens, closes and watches.

```
┌───────────────────────────── your application ─────────────────────────────┐
│ Profile: title, /api prefix, migrations boundaries app.state │
│ ┌──────────┐ ┌──────────┐ ┌──────────┐ │
│ │ module │ │ module │ │ module │ routers · models · config │
│ └────┬─────┘ └────┬─────┘ └────┬─────┘ listeners · events │
└────────┼──────────────┼──────────────┼───────────────────────────────────────┘
 ▼ ▼ ▼
┌───────────────────────────── dooservice-kernel ────────────────────────────┐
│ config · registry · events · lifespan · health · database · migrations │
│ errors as RFC 9457 · request id · security · throttle · field validation │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Testing a module in a few lines
`KernelHarness` (the `testing` extra) builds the app with your modules, an in-memory
database with the schema generated and the lifespan running, and gives you a client.
Its pytest
```

</details>

audit: sources {"semantic": {"rank": 2, "score": 0.6870556937937419}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 56. [ty09 · typo] terminal ui for postgress

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Highly relevant: TUI clients/monitors for PostgreSQL. Relevant: Postgres CLIs. Marginal: GUI Postgres clients.

**devrecated/grokbot-management-console** — Manage your Grok Bot routines in a simple Web UI. Review system logs from the Computer instance Grok Bots uses in detail. Persist logs and system state across sessions. Collaborate with your team in team time and share your Grok Bots. (I built this because I couldn't see all my routines in one place)  
Language: JavaScript · licence: MIT · topics: artificial-intelligence, cursor, cursor-ai, grok, grokbot, grokbot-alternative, grokbotalternative, grug, grugbrain, linux, llm, machine-learning, neondb, nextjs, vercel · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## GrugBot Console
grug have many bot. bots run routines. grug forget which bot do what, when, and did it work.

so grug make console. one page show all routines. grug see every run. grug pause routine, change schedule, change prompt. grug pause ALL routines with one button when cave on fire. grug chat with Grok Bot about routine. grug also see logs from box where bots live, how long box been awake, how hard box work, and how much bots been doing. grug get email when routine break.

**see demo first:** https://grugbot-console-demo.vercel.app

demo use fake bots and fake data. click all buttons. nothing break. nothing saved.

app is Next.js on Vercel plus any Postgres. few small shell and Python scripts live on box and talk to app over HTTPS. that it. no kubernetes. no message queue. grug happy.

## Why grug keep it simple
grug not like complexity demon. so console run in minutes, for free.

- **Vercel account** (free, no card) deploy Next.js. click, done.
- need server anyway, so **Next.js**: pages and API in one place.
- need data store, so **Postgres**. where it live not matter. lazy grug use free **Neon** through Vercel: run few commands, click few buttons.
- UI is **plain CSS**. no design system to learn.
- core is small on purpose. build on it for any use case. too lazy? make editor bot and ask it.

| Dependency | Why |
|---|---|
| Next.js | one app for pages and API routes; Vercel deploy it free |
| Postgres (`pg`) | boring, everywhere, free tiers; plain SQL, no ORM |
|
```

</details>

audit: sources {"semantic": {"rank": 23, "score": 0.660735688034132}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 57. [ki10 · known_item] stdlib numerical library for javascript

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly stdlib-js/stdlib. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**bytescale/bytescale-javascript-sdk** — Official Bytescale JavaScript SDK  
Language: TypeScript · licence: MIT · topics: file, file-upload, file-uploader, image-upload, image-uploader, javascript, javascript-library, library, npm-package, upload, upload-library · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
Use the Bytescale JavaScript SDK to upload, transform, and serve files at scale.

 Full SDK Documentation • Upload Widget • Media Processing APIs • Storage • CDN

## Installation

## For Node.js:
```bash
npm install @bytescale/sdk node-fetch
```

## For Browsers:
```bash
npm install @bytescale/sdk
```

If you'd prefer to use a script tag:

```html
<script src="https://js.bytescale.com/sdk/v3"></script>
```

## Uploading Files — Try on CodePen
This library is isomorphic, meaning you can upload files from Node.js, or the browser, or both.

## From Node.js:
```javascript
import * as Bytescale from "@bytescale/sdk";
import nodeFetch from "node-fetch";

const uploadManager = new Bytescale.UploadManager({
 fetchApi: nodeFetch, // import nodeFetch from "node-fetch"; // Only required for Node.js. TypeScript: 'nodeFetch as any' may be necessary.
 apiKey: "free" // Get API keys from: www.bytescale.com
});

uploadManager
 .upload({
 // Supported types:
 // - String
 // - Blob
 // - ArrayBuffer
 // - Buffer
 // - ReadableStream (Node.js), e.g. fs.createReadStream("file.txt")
 data: "Hello World",

 // ---------
 // Optional:
 // ---------

 // Required if 'data' is a stream.
 // size: 5098, // e.g. fs.statSync("file.txt").size

 // Required if 'data' is a stream, buffer, or string.
 mime: "text/plain",

 // Required if 'data' is a stream, buffer, or string.
 originalFileName: "my_file.txt"

 // Reports progress: bytesTotal, bytesSent, progress.
 // onProgress: ({ progress }) => console.l
```

</details>

audit: sources {"lexical": {"rank": 14, "score": 0.4469453692436218}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 58. [ty10 · typo] rust web framwork

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Same as te07: Highly relevant: web frameworks written in Rust; Relevant: Rust HTTP servers/routers; Marginal: Rust web apps.

**oxydb/rustbase-web** — This is the website for the Rustbase project. It is built using Next.  
Language: TypeScript · licence: Apache-2.0 · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Rustbase Web
This is the website for the Rustbase project. It is built using Next.
```

</details>

audit: sources {"lexical": {"rank": 10, "score": 0.4011082649230957}, "fuzzy_name": {"rank": 1, "score": 0.3478260934352875}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 59. [co08 · contribution] how to build from source and run the tests for a C++ graphics plugin

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**temet-ai/ask-kit-tests** — ask-kit kit: this project's checks, run for you: do the tests pass, does it build, lint and typecheck, which tests fail and why (test name, file, line, message), is a failure new since the last run, is a test flaky, what did the last run say; for npm, pnpm, yarn, pytest, cargo, go, make and just projects  
Language: JavaScript · licence: MIT · topics: ai-agents, ask-kit, ci, flaky-tests, lint, mcp, test-runner, testing, typecheck · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## What is in it
`checks.mjs` finds the project's checks, runs one to the end and records the run; `parse.mjs`
reads the failures out of the output. Its scripts are `run` (one check: verdict, failures, what
changed since the run before), `all` (typecheck, lint, test and build in turn), `commands` (what
checks exist), `last` (the last run of each check, and whether the code changed since),
`failure` (one failure in full from the log) and `flaky` (one check several times: what fails
always and what fails sometimes). The skills `why-test-fails` and `fix-type-error` are playbooks
the investigator loads for those jobs, and the `tester` role covers requests to run, explain or
fix tests. RECIPE.md says what it reads and runs, and how to rebuild it.

MIT licence.

## ask-kit-tests
An ask-kit kit that lets your coding agent's `ask` tool run
your project's tests, build, lint and typecheck. A cheap model runs the project's own check
commands outside your agent's context and answers with what failed: the test name, `file:line`,
the message and, for an assertion, expected and received; for a type error the TS code and the
whole message. The log stays on disk, not in your agent's context. Asked for a fix, it edits the
failing test or the code and runs the check again.

It does the job people give a test-runner subagent or a "run the checks" skill:

- Do the tests pass? Which fail, and why?
- Is everything green: typecheck, lint, tests and build?
- Did my change break anything that passed i
```

</details>

audit: sources {"lexical": {"rank": 11, "score": 0.6644779443740845}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 60. [ki05 · known_item] the Jenkins role strategy plugin

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly jenkinsci/role-strategy-plugin. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**jenkinsci/bytebase-plugin** — Native Bytebase SQL review and staged database rollouts for Jenkins Pipeline and Freestyle jobs.  
Language: Java · licence: MIT · topics: bytebase, database, deployment, jenkins-plugin · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Bytebase
Run Bytebase SQL review and staged database rollouts from Jenkins Pipeline or
Freestyle jobs. The plugin calls Bytebase directly; agents do not need the
Bytebase CLI, Go, or a container runtime.

Configuration reference · Pipeline example ·
CLI feature mapping · Publishing

Bytebase is available from the Jenkins Update Center. On **Jenkins 2.555.3 or
newer**, open **Manage Jenkins → Plugins → Available plugins**, search for
**Bytebase**, and install it with its dependencies. Java 21 or 25 is required.
If it is not listed, refresh the update information under **Advanced settings**.

Plugin page ·
Official releases

Official releases use the Jenkins JEP-229 delivery workflow. See the
publishing guide for release and installation verification.

## Development
Build and run tests with `mvn -B -ntp clean verify`; the artifact is
`target/bytebase.hpi`. The Linux CI matrix and Jenkins baseline are declared in
`Jenkinsfile`, the GitHub workflow, and `pom.xml`. The root `Jenkinsfile` uses the Jenkins project's
`buildPlugin` library. GitHub Actions provide build verification and Jenkins
Security Scan. Examples are consumer pipelines, separate from repository CI.

See the development guide for source boundaries, test
suites, and repository guidance checks.

API compatibility has been exercised against Bytebase 3.22.1. Harness tests cover
credentials, connection selection, quality gates, resource creation, staged
execution, interruption, and inspection. Lab evidence
records t
```

</details>

audit: sources {"lexical": {"rank": 14, "score": 0.4658530056476593}, "semantic": {"rank": 2, "score": 0.6865490674973315}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 61. [me08 · metadata] HTTP client library in C++

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: HTTP client libraries. Relevant: networking libraries with HTTP support. Marginal: HTTP servers. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**CLIuno/CLIuno-Drogon-template** — CLIuno Drogon template — C++17 (Drogon) REST backend serving the shared CLIuno contract (auth, todos, posts, users, follows).  
Language: C++ · licence: AGPL-3.0 · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## CLIuno Drogon template
The CLIuno demo app as a **Drogon (C++17)** REST API — auth (JWT with refresh, reset,
email verification, OTP), users, todos, posts + comments, follows and roles — serving the
shared CLIuno contract under `/api/v1` on SQLite. Registering the first user creates the
`user` role automatically, so a fresh clone works against an empty database.

## Build & run
Drogon and its toolchain are easiest to get from the official image:

```bash
# build
docker run --rm -v "$PWD":/app -w /app -e CC=gcc-11 -e CXX=g++-11 \
 drogonframework/drogon:latest \
 bash -lc "cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j$(nproc)"

# run (serves http://localhost:3000/api/v1)
docker run --rm -v "$PWD":/app -w /app -p 3000:3000 \
 drogonframework/drogon:latest bash -lc "./build/cliuno_drogon"
```

Or, with Drogon installed locally (`cmake`, `drogon`, `sqlite3`, `openssl`, `jsoncpp`):

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j
PORT=3000 ./build/cliuno_drogon
```

`PORT`, `DB_FILE`, and `JWT_SECRET_KEY` are read from the environment (see `.env.example`).

## Layout
- `main.cc` — listener + SQLite schema creation on startup.
- `utils/Helpers.{h,cc}` — JSON envelopes, PBKDF2 password hashing, HS256 JWTs,
 RFC 6238 TOTP, and Bearer authentication (all on OpenSSL).
- `controllers/` — one Drogon `HttpController` per resource (Auth, User, Todo, Post,
 Comment, Follow, Role), routes declared with `ADD_METHOD_TO("/api/v1/...
```

</details>

audit: sources {"semantic": {"rank": 22, "score": 0.6753384687712649}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 62. [co13 · contribution] Java library accepting first-time contributors

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**jeetarc/SimpleDownloader** — A modern Android download manager library designed to simplify complex file downloading behind a simple API  
Language: Java · licence: Apache-2.0 · topics: android, android-downloader, android-library, database, downloader, filedownloader, java, kotlin, modan, scoped-storage, simpledownloader · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## SimpleDownloader
SimpleDownloader is an Android file downloader library. It handles the parts that usually make downloading difficult: queues, concurrent downloads, pause and resume, unstable networks, scoped storage, task persistence, foreground, notifications, progress updates, etc.

**A simple API:**

```java
DownloadTask task = SimpleDownloader.getInstance(context)
 .startDownload(DownloadRequest.from(folderPath, FileName.AUTO, fileUrl));
```

**Screenshots:**

**Sample APK to test:**
SimpleDownloader-sample-1.1.0.apk

## Installation
Add JitPack to your repositories:

```gradle
dependencyResolutionManagement {
 repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
 repositories {
 google()
 mavenCentral()
 maven { url "https://jitpack.io" } // add this
 }
}
```

Add SimpleDownloader to your app module:

```gradle
dependencies {
 implementation "com.github.jeetarc:SimpleDownloader:1.1.0"
}
```

## Setup
If you enable notifications, add:
```xml
<uses-permission android:name="android.permission.POST_NOTIFICATIONS" />
```
On Android 13 and newer, request this permission at runtime.

If you enable `enableForeground(true)`, also add:
```xml
<uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
<uses-permission android:name="android.permission.FOREGROUND_SERVICE_DATA_SYNC" />
```
Foreground mode automatically enables notifications. You can also use `enableNotifications(true)` without foreground mode.

If using normal filesystem path, add:
``` XML
<u
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.5499929785728455}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 63. [ty10 · typo] rust web framwork

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Same as te07: Highly relevant: web frameworks written in Rust; Relevant: Rust HTTP servers/routers; Marginal: Rust web apps.

**totoval/framework** — An out-of-the-box artisan API web-framework written in go.  
Language: Go · licence: MIT · topics: api, command-line, gin, go, job-dispatcher, laravel, nsq, rbac, redis, scheduler, totoval, web-framework · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## About Totoval
> Note: This repository contains the core code of the Totoval framework. If you want to build an application using Totoval, visit the main Totoval repository.

Totoval is an API web framework that helps Golang engineers build a performance-boiled project quickly, easily, and securely. It is more like a scaffolding, respecting Golang's programming philosophy, supported by a number of highly acclaimed, high-performance core components, as well as many easy-to-use components to quickly adapt to more business scenarios. We also believe that development must be an enjoyable and creative experience. Totoval frees developers from the painful coding process. Do less, think more.

## Roadmap
- [x] Env Configuration
- [x] Groupable Router
- [x] Request Middleware
- [x] Request Validator
- [x] Database Migration
- [x] Model Validator
- [x] Model Helper - such as `Pagination`
- [x] BigInt,BigFloat Support
- [x] Orm: Mysql
- [x] User Token JWT Support
- [x] Random Code Generate and Verification
- [x] Random String Helper
- [x] Locale Middleware
- [x] Gin Validator Upgrade to v9
- [x] Password Encryption
- [x] Validation Error Multi-Language Support
- [x] Request Logger Middleware
- [x] Infinity User Affiliation System
- [x] User Email Validation via Notification
- [x] Views Support
- [x] Language Package
- [x] Cache: Memory
- [x] Cache: Redis
- [x] Queue, Worker `nsq`
- [x] Event, Listener
- [x] Custom Artisan Command Line
- [x] Task Scheduling
- [x] Logo
- [x] Http Reque
```

</details>

audit: sources {"fuzzy_name": {"rank": 2, "score": 0.3333333432674408}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 64. [ki10 · known_item] stdlib numerical library for javascript

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly stdlib-js/stdlib. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**CoBrALab/NormativeModelWeb** — Browser-based web app scoring DTI and NODDI maps against voxelwise normative models  
Language: JavaScript · licence: MIT · topics: dti, javascript, machine-learning, neuroimaging, normative-modeling, web-app · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## NormativeModelWeb
This repository develops **Normative DWI** (`apps/normative-dwi`), a browser-only Neurodesk webapp that scores DTI/NODDI maps against the voxelwise normative models trained in `proc_nm`, and its package and command line (`packages/normative-dwi`). Both are laid out exactly as they will sit in `neurodesk/webapps`, and this repository adds what they need to build and test against the real upstream code.

## Setup
You need Node ≥ 22.12 with corepack. pnpm 11.7 is pinned in `package.json`.

```bash
git submodule update --init
bash tools/link-upstream.sh
pnpm dev # http://localhost:5173/normative-dwi/
pnpm test # the package's and the app's Node tests
node packages/normative-dwi/bin/normative-dwi.js --help
```

See the app README for the model store and the UI, and the package README for the command line, the code, and the tests and their data variables.

## Layout
| Path | What |
|---|---|
| `apps/normative-dwi/` | The app (UI, WebGPU adapter, browser cache), with its docs (`docs/`: glossary, ADRs) |
| `packages/normative-dwi/` | `@neurodesk/normative-dwi`: store reader, float64 kernel, image I/O and the `normative-dwi` command line, with their tests and the Python oracle (`validation/`) |
| `vendor/webapps/` | `neurodesk/webapps` as a submodule, pinned to a commit; supplies the shared components, build scripts and checks |
| `upstream/registry.patch` | Everything the app changes upstream outside `apps/normative-dwi` and `packages/normative-dwi`: registry ent
```

</details>

audit: sources {"semantic": {"rank": 25, "score": 0.6687837835341184}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 65. [me08 · metadata] HTTP client library in C++

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: HTTP client libraries. Relevant: networking libraries with HTTP support. Marginal: HTTP servers. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**vixcpp/cli** — Official command-line interface for Vix.cpp.  
Language: C++ · licence: MIT · topics: backend, cpp, cpp20, cross-platform, http-server, modular, repl, runtime, vix, vix-cli, vixcpp · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Vix.cpp CLI Module
Official command-line interface for Vix.cpp.

The Vix CLI provides a modern developer workflow for C++ projects: create, build, run, test, format, manage dependencies, inspect the environment, package applications, and deploy projects.

## Quick start
```bash
vix new app
cd app
vix install
vix dev
```

Build and run:

```bash
vix build
vix run
```

Run tests and checks:

```bash
vix test
vix check
vix fmt
```

## Build

## Standalone CLI build
```bash
git clone https://github.com/vixcpp/vix.git
cd vix/modules/cli

cmake -B build -S .
cmake --build build -j$(nproc)
```

Run the binary:

```bash
./build/vix
```

## Full Vix build
```bash
git clone https://github.com/vixcpp/vix.git
cd vix

cmake -B build -S .
cmake --build build -j$(nproc)
```

## Documentation
Full CLI documentation:

https://docs.vixcpp.com/cli/

## Script mode
Run a single C++ file directly:

```bash
vix run main.cpp
```

You can also run a C++ file directly:

```bash
vix main.cpp
```

## Dependency management
```bash
vix add @softadastra/json
vix install
vix update
vix list
vix remove @softadastra/json
```

More information:

https://docs.vixcpp.com/cli/add

## Project information
```bash
vix info
vix doctor
```

More information:

https://docs.vixcpp.com/cli/info

## CLI help
```text
$ vix -h

Usage:
 vix <command> [options]
 vix <file.cpp>
 vix help <command>

Common commands:
 new <name> Create a new Vix project
 init Initialize the current directory
 add <package> Add a dependency
 
```

</details>

audit: sources {"semantic": {"rank": 11, "score": 0.6879469509235673}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 66. [nl09 · nl_discovery] sanitize HAR files and logs to remove tokens and personal data

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: redacts secrets/PII from HAR or log files. Relevant: general log/PII redaction tools. Marginal: secret scanners that only detect.

**smartpointer-com/slack-scrollback** — Slack history and search for humans and AI agents, from the command-line, using only a bot token  
Language: Python · licence: MIT · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## slack-scrollback
Slack history and search for humans and AI agents, from the command-line, using
only a bot token.

An agent with shell access can already talk to Slack; what it usually cannot do
is *read what was said*. `slack-scrollback` fills that gap and nothing else: six
subcommands that fetch channel history, follow a thread, search messages, list
what is visible, maintain a local archive, and turn a shared file into local
bytes. It cannot post, edit, react, or delete — that is enforced in code, not by
convention.

```
$ slack-scrollback history '#general' --since today
[2026-07-15 09:02] alice: morning — deploy is green
[2026-07-15 09:14] bob: nice. shipping the billing fix today?
 [2026-07-15 09:20] alice: yes, after standup
[2026-07-15 11:40] carol: [file: q3-plan.pdf]
```

- **Read-only by construction.** An explicit allowlist of Slack methods is
 checked before any request is built, so a token that happens to carry
 `chat:write` still cannot write. See Read-only.
- **Bot tokens only.** A bot sees what it was invited to. A user token would see
 whatever the person can see, which is a different and much larger boundary, so
 user tokens are rejected outright.
- **Stateless reads, one well-marked exception.** The read commands fetch Slack
 fresh by default. `sync` owns the only state — a local archive it alone
 writes — and any answer served from it says so. See The archive.
- **No dependencies.** Pure Python 3.11+ standard library (SQLite included).
 The venv exist
```

</details>

audit: sources {"lexical": {"rank": 26, "score": 0.557457685470581}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 67. [ki05 · known_item] the Jenkins role strategy plugin

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly jenkinsci/role-strategy-plugin. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**MogRex-Limited/wardn** — Simple, opinionated authorization for Go. Define your own roles, permissions and scopes; wardn handles the rest.  
Language: Go · licence: Apache-2.0 · topics: abac, access-control, authorization, go, golang, golang-library, middleware, multi-tenant, permissions, rbac, rebac, sdk, sdk-go · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## wardn
**Simple, opinionated authorization for Go.**

Define your roles, permissions and tenancy in one file. wardn stores them, checks every request,

stops privilege escalation and keeps an audit trail, inside your app, on the database you already run.

Documentation · Quick start · Examples · Security · Changelog

---

Every product needs to answer the same question: *is this user allowed to do this, here?* Most teams answer it with a hand-built role system that grows a little more fragile with every feature. wardn replaces it with one small library:

- **Your model, not ours.** wardn knows nothing about banks, schools or SaaS. Your product declares its own permissions, roles and scope tree: flat, one level, or as deep as it needs.
- **No new infrastructure.** wardn is a library, not a server. It runs in your process and keeps its data in your PostgreSQL, MySQL, MariaDB, SQLite or MongoDB database.
- **Safe by default.** Default deny. Deny always wins. Any error means "no". Error responses reveal nothing. None of this can be switched off.

```text
organisation:acme ada → org_admin (everything in Acme)
 └── region:south
 └── branch:lagos bayo → teller (this branch only)
 tolu → loan_officer (until Friday)
```

## Quick start
**1. Install** (Go 1.26 or newer):

```bash
go get github.com/MogRex-Limited/wardn@latest
```

**2. Describe your product** in `wardn.yaml`:

```yaml
scopes:
 organisation: {}
 branch: { parent: organisation }

permissions:
 customer:view: View custom
```

</details>

audit: sources {"semantic": {"rank": 29, "score": 0.6276633726771484}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 68. [ki05 · known_item] the Jenkins role strategy plugin

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly jenkinsci/role-strategy-plugin. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**FlowToolsOrg/flowtools** — An extensible, cross-platform toolbox powered by a plugin runtime. Desktop-first, capability-based architecture with unified React UI.  
Language: Rust · licence: Apache-2.0 · topics: ai-tools, flowtools, platform, plugin, react, tools, typescript, utility-application · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Flow Tool
G7 is complete within the approved Windows/T1 functional prototype scope:
journaled file commit/retry/undo, two real managed media plugins, scheduling,
reminders, launcher search and Desktop settings share the Runtime and CLI.
See usage and validation and the
completion matrix for limits and gate evidence.

2026-11-03：维护者明确授权按 Windows 固定 T1 功能原型完成 G7，允许精确锁定的官方源码 FFmpeg/ffprobe 通过原受管工具链用于实际功能。正式发行、Windows 代码签名和独立安全/许可证审核保持 pending；人工验收为 waived。本授权仅覆盖固定内置流程，不开放任意工具路径、第三方代码或绕过当前 grant/身份/排空检查。

The following implementation notes retain their historical stage conclusions;
their pending G7 statements are superseded by the current completion matrix above.

G6 adds explicit interrupted-queue disposition:
T0 can confirm cancellation of an unchanged tool queue proven never to have run.
The original guarded transaction commits before its artifact references release;
private input and physical images remain. Native history, GC, activation and G7
file/media delivery remain pending; no plugin or client execution authority follows.

G6 adds current T0 media-effect admission:
fixed T1 callbacks recheck the accepted signed artifact, actual consumer binding,
task record and delegated grants. The borrowed context exposes diagnostic pins;
native process execution and user-file publication remain pending.

G6 adds a fixed media completion projection:
exit zero, complete progress, and independently probed output metadata must agree
with the observed nonempty file size and fixed outpu
```

</details>

audit: sources {"lexical": {"rank": 6, "score": 0.5585352182388306}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 69. [ty09 · typo] terminal ui for postgress

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Highly relevant: TUI clients/monitors for PostgreSQL. Relevant: Postgres CLIs. Marginal: GUI Postgres clients.

**profullstack/ferroframe** — FerroFrame (Svelte-host TUI for Node.js)  
Language: JavaScript · licence: MIT · topics: cli, node, terminal, tui · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## FerroFrame 🦀
> A Svelte-host TUI framework for Node.js - Build terminal interfaces with the power of Svelte

FerroFrame brings the declarative, component-based approach of Svelte to terminal user interfaces. Write TUIs using familiar web development patterns while leveraging Svelte's reactivity and compilation optimizations.

## 🚀 Quick Start
```bash
# Install FerroFrame CLI globally
pnpm add -g @profullstack/ferroframe

# Create a new FerroFrame app
ferro new my-tui-app

# Navigate to your app
cd my-tui-app

# Start development server
ferro dev
```

## 📦 Installation

## Global CLI Installation
```bash
# Install the FerroFrame CLI globally
pnpm add -g @profullstack/ferroframe

# Verify installation
ferro --version
```

## Project Dependencies
```bash
# Add to existing project
pnpm add @ferroframe/core @ferroframe/components

# For Svelte integration
pnpm add @ferroframe/svelte-adapter svelte
```

## Development
```bash
# Start development server with hot reload
ferro dev # Shows help
ferro dev core # Watch core package
ferro dev components # Watch components package
ferro dev svelte-adapter # Watch svelte-adapter
ferro dev example hello-world # Run hello-world example
ferro dev example svelte-todo # Run svelte-todo example
```

## Building & Testing
```bash
# Build all packages for production
ferro build

# Run tests
ferro test

# Watch files and run tests automatically
ferro watch

# Lint your code
ferro lint

# Format code with Prettier
ferro format
```

## 🛠️ Developme
```

</details>

audit: sources {"semantic": {"rank": 27, "score": 0.6564896925712365}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 70. [co08 · contribution] how to build from source and run the tests for a C++ graphics plugin

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**FlowToolsOrg/flowtools** — An extensible, cross-platform toolbox powered by a plugin runtime. Desktop-first, capability-based architecture with unified React UI.  
Language: Rust · licence: Apache-2.0 · topics: ai-tools, flowtools, platform, plugin, react, tools, typescript, utility-application · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Flow Tool
G7 is complete within the approved Windows/T1 functional prototype scope:
journaled file commit/retry/undo, two real managed media plugins, scheduling,
reminders, launcher search and Desktop settings share the Runtime and CLI.
See usage and validation and the
completion matrix for limits and gate evidence.

2026-11-03：维护者明确授权按 Windows 固定 T1 功能原型完成 G7，允许精确锁定的官方源码 FFmpeg/ffprobe 通过原受管工具链用于实际功能。正式发行、Windows 代码签名和独立安全/许可证审核保持 pending；人工验收为 waived。本授权仅覆盖固定内置流程，不开放任意工具路径、第三方代码或绕过当前 grant/身份/排空检查。

The following implementation notes retain their historical stage conclusions;
their pending G7 statements are superseded by the current completion matrix above.

G6 adds explicit interrupted-queue disposition:
T0 can confirm cancellation of an unchanged tool queue proven never to have run.
The original guarded transaction commits before its artifact references release;
private input and physical images remain. Native history, GC, activation and G7
file/media delivery remain pending; no plugin or client execution authority follows.

G6 adds current T0 media-effect admission:
fixed T1 callbacks recheck the accepted signed artifact, actual consumer binding,
task record and delegated grants. The borrowed context exposes diagnostic pins;
native process execution and user-file publication remain pending.

G6 adds a fixed media completion projection:
exit zero, complete progress, and independently probed output metadata must agree
with the observed nonempty file size and fixed outpu
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.7315447926521301}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 71. [co08 · contribution] how to build from source and run the tests for a C++ graphics plugin

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**tokeira/dagger-rust-toolchain** — Dagger module that runs rustfmt, clippy, tests, cargo check, cargo-deny and rustdoc over Cargo workspaces, maintained by Tokeira. Not affiliated with Dagger, Inc.  
Language: Rust · licence: Apache-2.0 · topics: cargo, ci-cd, claude-code, clippy, continuous-integration, dagger, dagger-module, dang, devops, rust, rustfmt · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## rust
A Dagger module that runs the Rust toolchain's checks over the Cargo
workspaces of a repository: rustfmt, clippy and tests for each package, and cargo check,
cargo-deny and rustdoc for each workspace. It is written in Dang, Dagger's module
language, and takes its shape from dagger.io/go. It is
maintained by Tokeira, and is not affiliated with Dagger, Inc.

Its slow steps are keyed on their inputs alone and mount no cache volume, so any engine
that has run a step can serve it again: the toolchain install, the crate download and the
dependency build. The lanes that compile the workspace's own packages keep their work in
cache volumes, so that after an edit Cargo compiles only what the edit reaches.

## Install
In the `dagger.toml` of a repository that holds Rust code:

```toml
[modules.rust]
source = "github.com/tokeira/dagger-rust-toolchain@v0.3.2"
```

Start with no settings. First run says what the module then finds, and
which settings a repository may come to need.

The module needs Dagger `v1.0.0-beta.27` or later:
Supported engines has the policy.

```console
$ dagger check -l --all --rust # each check, for each workspace and package
$ dagger check --rust # every check
$ dagger check --rust --check=clippy # clippy, every package
$ dagger check --rust-package=crates/core # every check of one package
$ dagger generate --rust # rustfmt, every package
$ dagger call rust workspace --path . fetched # a layer, to inspect it
```

Large workspaces has the settings for a wo
```

</details>

audit: sources {"lexical": {"rank": 3, "score": 0.6940999031066895}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 72. [ki10 · known_item] stdlib numerical library for javascript

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly stdlib-js/stdlib. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**xibang/node-common** — Node.js 通用类封装 https://npmjs.org/package/@xibang/node-common  
Language: JavaScript · licence: Apache-2.0 · topics: common, node, sdk · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## 安装
```
npm install @xibang/node-common --save
```

## 使用
ES7:

```js
const { md5 } = require('@xibang/node-common');

console.log(md5('1'));
```

## isNumber
判断是否为数字

Source:

* index.js, line 95

## isObject
判断是否为对象

Source:

* index.js, line 102

## uuid
生成GUID

Source:

* index.js, line 70

## Parameters:
Name

Type

Description

`inputPattern`

string

时间格式,默认为'yyyy-MM-dd hh:mm:ss'

`inputDate`

any

输入时间,默认为当前

Source:

* index.js, line 43

## getDefer() → {Promise.defer}
getDefer

Source:

* index.js, line 181

## Returns:
defer对象

Type

Promise.defer

## getTimestamp() → {int}
获取UNIX标准时间戳

Source:

* index.js, line 31

## Parameters:
Name

Type

Description

`str`

string

待加密字符串

`type`

string

sha1或sha256

`key`

string

密钥

Source:

* index.js, line 234

## Parameters:
Name

Type

Description

`num`

int

IP数值

Source:

* index.js, line 262

## Parameters:
Name

Type

Description

`ip`

str

IP地址，如1.2.3.4

Source:

* index.js, line 245

## Parameters:
Name

Type

Description

`obj`

*

任意

Source:

* index.js, line 113

## Parameters:
Name

Type

Description

`obj`

*

任意

Source:

* index.js, line 83

## Parameters:
Name

Type

Description

`str`

string

JSON字符串

`default`

object

默认值 {}

Source:

* index.js, line 15

## Parameters:
Name

Type

Description

`str`

string

Source:

* index.js, line 199

## Parameters:
Name

Type

Description

`n`

int

数值

`len`

int

补位长度

`char`

char

补位字符，默认：0

Source:

* index.js, line 283

## Parameters:
Name

Type

Desc
```

</details>

audit: sources {"semantic": {"rank": 15, "score": 0.7017726479904378}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 73. [ty09 · typo] terminal ui for postgress

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Highly relevant: TUI clients/monitors for PostgreSQL. Relevant: Postgres CLIs. Marginal: GUI Postgres clients.

**Quant-ui/quant-ui-cli** — QuantUI CLI is a command-line tool that allows React developers to quickly install lightweight, CSS-only UI components into their projects.  
Language: JavaScript · licence: MIT · topics: cli, cs, library, react · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## QuantUI CLI - A Minimalistic UI Component Library for React
QuantUI CLI is a command-line tool that allows React developers to quickly install lightweight, CSS-only UI components into their projects. Instead of installing an entire UI library, you can fetch only the components you need, keeping your project clean and optimized.

## 📦 Installation & Usage

## Install QuantUI CLI
To install the QuantUI CLI run:

```bash
npm i quant-ui-cli
```

Now, you can use the CLI to install components.

## ✨ Features
- Install Only What You Need – No bloated dependencies, just fetch the required components.
- CSS-Only Components – Minimalistic and highly customizable styles without JavaScript overhead.
- Zero Configuration – Works instantly in any project structure.
- Easy-to-Use CLI – Simple commands for adding, listing, and removing components.

## Add a Component
To install a specific component (e.g., button), run:

```bash
npx quant add button
```

This will copy the Button component into your project’s components/ui directory.

## List Available Components
To view a list of available components, you can run:

```bash
npx quant list
```

## Remove Specific Component
This will remove the component you specify (e.g., button) from your project’s components/ui directory.

```bash
npx quant remove button
```

## Usage
Once the components are installed, you can use them in your React or HTML-based projects. Here’s how to use the Button component:

```bash
import { Button } from '@/compone
```

</details>

audit: sources {"lexical": {"rank": 12, "score": 0.43636590242385864}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 74. [nl19 · nl_discovery] provision cloud infrastructure from code

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: infrastructure-as-code frameworks/tools. Relevant: IaC modules/providers. Marginal: deployment scripts for one service.

**ai-infra-curriculum/ai-infra-engineer-learning** — AI Infrastructure Engineer Learning Track - Production ML infrastructure curriculum (2-4 years experience)  
Language: Python · licence: MIT · topics: ai, ai-infrastructure, career-development, curriculum, devops, education, engineer, kubernetes, learning, learning-resources, machine-learning, mlops, sre · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## AI Infrastructure Engineer - Learning Path
> 🎓 Part of the free, open-source **AI Career Curriculum** ecosystem — Infrastructure · ML Engineering · AI Engineering · Governance · Startup · Workforce.

> 💜 **Sponsor this curriculum** — sponsorships keep the whole open-source AI Career Curriculum free and moving.

*Master AI Infrastructure Engineering through hands-on projects and practical learning*

Prerequisites • Getting Started • Curriculum • Projects • Resources

---

## 🎯 Overview
This repository contains a **complete, production-ready learning path** for becoming an **AI Infrastructure Engineer**. Through comprehensive modules, real-world projects, and production-grade code stubs with educational TODO comments, you'll develop the skills needed to build, deploy, and maintain ML infrastructure at scale.

**Repository Status:** ✅ **100% COMPLETE** - All modules and projects ready for learning!

## Why This Learning Path?
- 🎓 **Industry-Aligned**: Based on actual job requirements from FAANG and top tech companies
- 💻 **Hands-On**: Code stubs with TODO comments guide you through real implementations
- 🏗️ **Production-Ready**: Learn patterns used at Netflix, Uber, Airbnb, OpenAI
- 📊 **Career-Focused**: Directly maps to $120k-$180k AI Infrastructure Engineer roles
- 🚀 **Progressive**: 10 modules building from basics to advanced LLM infrastructure
- 🔥 **Modern Stack**: 2024-2025 technologies (vLLM, RAG, GPU optimization)

---

## 🎓 Prerequisites

## Minimum Requirements
If se
```

</details>

audit: sources {"lexical": {"rank": 9, "score": 0.4585888683795929}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 75. [nl09 · nl_discovery] sanitize HAR files and logs to remove tokens and personal data

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: redacts secrets/PII from HAR or log files. Relevant: general log/PII redaction tools. Marginal: secret scanners that only detect.

**kellan-agents/websnap** — Screenshot and PDF service around Playwright-Chromium with a placement-first security posture  
Language: JavaScript · licence: MIT · topics: headless-browser, pdf, playwright, screenshots, security · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## websnap — web screenshot and PDF service
Websnap is a small HTTP service that screenshots web pages and prints them
to PDF, at desktop defaults or with real device emulation (named Playwright
presets or a custom viewport). It exists for workflows that need to *see* a
rendered page but cannot run a browser themselves: AI coding agents on
browserless machines, CI pipelines checking layout regressions, chatops
commands that answer with an image. Layout truth lives in the rendered
page, not in the source — a button hidden by a responsive rule passes every
structural check of the HTML/CSS and still ships invisible on phones. You
`curl` a URL, save the PNG, and look at it (a vision model, a teammate, a
diff tool).

Design record: `docs/design.md`. An agent-facing usage
skill lives in `skill/SKILL.md`.

## Setup
Requires Node ≥ 22.

```bash
npm ci
npx playwright install chromium # ~150 MB, once
```

For a dev/test host that must stay browser-free, the unit tests run without
one: `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci && npm test`. The
browser-gated end-to-end tests skip with a printed reason there and run
where a Chromium is installed.

## Testing
`npm test` runs everywhere: unit tests need no browser and no network
beyond loopback. Browser-gated end-to-end tests (real Playwright against a
local fixture page, including a redirect that must be refused) run on
hosts with a usable Chromium and skip with a printed reason where none is
installed. CI (`.github/workflows/ci.yml`) in
```

</details>

audit: sources {"semantic": {"rank": 11, "score": 0.6412262252281984}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 76. [nl19 · nl_discovery] provision cloud infrastructure from code

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: infrastructure-as-code frameworks/tools. Relevant: IaC modules/providers. Marginal: deployment scripts for one service.

**hereandnowai/claude-code-hooks-for-beginners** — Learn Claude Code hooks by playing: nine beginner-friendly Python hooks, a detective game and a self-test. No coding needed.  
Language: Python · licence: MIT · topics: ai, anthropic, beginners, claude-code, claude-code-hooks, hereandnowai, hooks, python · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Teach your robot some house rules
**Time:** about 3 hours, in 15–20 minute chunks. Stop anywhere.
**You need:** VS Code, Claude Code signed in, and Python 3 installed. That is all.
**You do not need:** any coding experience. Every file is already written. You change one word in a switchboard, edit a line or two, and paste prompts.

Everything lives in this repository. Open **this folder** in VS Code, not a folder above it, and start Claude Code from inside it.

**Get it:**

```
git clone https://github.com/hereandnowai/claude-code-hooks-for-beginners.git
cd claude-code-hooks-for-beginners
code .
```

Then run the self-test in the VS Code terminal to confirm the machine is ready:

```
python3 .claude/hooks/selftest.py
```

Teaching with GitHub Copilot instead? The same lesson for Copilot lives at github-copilot-hooks-for-beginners.

---

## What this lesson teaches
Learners already know that Claude follows instructions, prompts and skills. All of those *ask* Claude to behave. A hook *makes* it behave. A hook is a tiny program that Claude Code runs at a fixed moment, and that program can whisper to Claude, watch it, refuse it, or send it back to redo work.

The lesson never says that in the abstract. It shows nine hooks, each with one job and one silly name, and the learner discovers the idea by playing.

| # | Hook | Moment it fires | What the learner sees |
|---|---|---|---|
| 1 | The Greeter | a new session starts | Claude knows a nickname nobody typed |
| 2 | The Diary |
```

</details>

audit: sources {"lexical": {"rank": 5, "score": 0.48466742038726807}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 77. [am01 · ambiguous] go

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: the Go programming language (libraries/tools/learning resources), the board game Go. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**go-acp/acp** — Go (golang) SDK for the Agent Client Protocol (ACP)  
Language: Go · licence: MIT · topics: acp, agent-client-protocol, ai-agents, coding-agents, go, golang, json-rpc, sdk · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## acp
A Go (golang) SDK for the Agent Client Protocol (ACP).

This is an independent project, not affiliated with the ACP project.

```
go get github.com/go-acp/acp@latest
```

Requires Go 1.27. No dependencies outside the standard library.

## Status
- **Protocol:** ACP version 2. The SDK tracks the v2 schema on upstream `main`, ahead of the v2 releases. The pinned commit is in `schema/VERSION`. Items that only the unstable schema has are marked `Unstable:` in their docs.
- **Versioning:** until v1.0.0, a minor release can change the API.
- **Conformance:** an example agent built on the SDK passes the official `acp-tck` in v2 mode, and interoperates with the official TypeScript and Rust SDKs.

## Packages
| Package | Contents |
| --- | --- |
| `acp` | Protocol types, errors, and the `Transport` interface |
| `client` | The Client side of a connection |
| `agent` | The Agent side of a connection |
| `transport` | Transports over stdio, a subprocess, or an in-process pipe |
| `state` | Optional session state built from updates, and history for replay |

## Documentation
- Getting started: a minimal Client and Agent.
- Architecture: the connection model, cancellation, what the SDK enforces, and known limitations.
- Protocol types: how the schema maps to Go types.
- Development: tests, code generation, and schema updates.
```

</details>

audit: sources {"semantic": {"rank": 1, "score": 0.7296671046017086}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 78. [ty09 · typo] terminal ui for postgress

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Highly relevant: TUI clients/monitors for PostgreSQL. Relevant: Postgres CLIs. Marginal: GUI Postgres clients.

**elasticias/elasticias-framework-ui** — Shared Angular libraries powering the Elasticias ecosystem - PrimeNG wrappers, CRUD screen framework, and services. Published as @elasticias/* on npm.  
Language: TypeScript · licence: MIT · topics: angular, angular-library, angular-ui, crud-framework, elasticias, frontend, monorepo, ngx-translate, nx, primeng, typescript, ui-components · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Elasticias Framework UI
Shared Angular libraries for the Elasticias ecosystem, published as public `@elasticias/*` packages on npmjs.com.

This is a **libs-only** Nx workspace. No apps live here — apps remain in their respective .NET repos and consume these libraries via npm.

## Install
```bash
npm install @elasticias/types @elasticias/utils @elasticias/core @elasticias/screens @elasticias/ui
```

No `.npmrc` or auth token required — packages are public on npmjs.com.

## Getting Started
```bash
# Install dependencies
npm install

# Build all libraries
npx nx run-many -t build --projects=types,utils,core,screens,ui

# Run tests
npx nx run-many -t test

# Lint
npx nx run-many -t lint

# Build a single library
npx nx build core
```

## Local Development (npm link)
The fastest way to iterate on shared libraries during development. Changes are picked up instantly after rebuilding — no version bumps, no publishing.

## Setup
```bash
./link-all.sh
```

This script:
1. Builds all libs (`types`, `utils`, `core`, `screens`, `ui`)
2. Creates global npm symlinks from each `dist/libs/<lib>`
3. Links them into the ElasticERP ClientApp's `node_modules`

## Local Development (Verdaccio)
Use the local Verdaccio registry to test library changes as if they were published — useful for validating the full publish flow before pushing to npmjs.com.

## Setup
```bash
# Terminal 1: start Verdaccio
npx nx run @elasticias/framework-ui:local-registry

# Terminal 2: build & publish
./publish-local.sh
```

</details>

audit: sources {"lexical": {"rank": 14, "score": 0.4267892837524414}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 79. [nl19 · nl_discovery] provision cloud infrastructure from code

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: infrastructure-as-code frameworks/tools. Relevant: IaC modules/providers. Marginal: deployment scripts for one service.

**groundhold/groundhold** — Typed infrastructure contracts: declare what must be true, verify deterministically, execute sealed. Experimental v0.x — an RFC you can run, not GA.  
Language: Go · licence: Apache-2.0 · topics: aws, azure, cloud, devops, gcp, infrastructure-as-code, kubernetes, verification · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Groundhold
> AI should not write Terraform. It should emit verifiable contracts —
> and a deterministic runtime should validate, gate, execute and prove them.

**Status: public, experimental (`v0.x`) — an RFC you can run, not GA.**
An honest self-assessment — what is proven vs merely built vs designed — lives in
`docs/MATURITY.md`: the verification core is proven and
adversarially hardened; execution has closed the loop against all three clouds and
Kubernetes — 144 of the 145 services have now been run against a real cloud, and a
real k3s/k8s cluster exercised all ten mapped services (D509–D549). Read that
precisely: "field-tested" means it ran against a real cloud — mostly **our own**
accounts, each run cited in `docs/COVERAGE.md` — **not** that an
external operator ran it. The external track record is one AWS pilot that filed 36
findings; there is no external security audit, and there is one production incident
groundhold contributed to (2026-07-26 — it did not cause a bad deploy, it removed the
signal that would have surfaced one).

## Building from source, and the gates
For working *on* Groundhold rather than with it. Requirements: Go ≥ 1.25,
Python ≥ 3.12 + PyYAML. Nothing else — the runtime is stdlib + yaml only.

```
make check # every gate: vet + all suites, both implementations
cd go && go build -o ../bin/groundhold-go ./cmd/groundhold # the CLI binary
make verify # verify the example candidate against the example contract
make conformance-go # just the Go runtime
```

</details>

audit: sources {"semantic": {"rank": 1, "score": 0.7332475145453458}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 80. [te17 · tech_discovery] WebAssembly runtime

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: Wasm runtimes/VMs. Relevant: Wasm toolchains or embedding SDKs. Marginal: apps compiled to Wasm.

**kubewarden/runtime-enforcer** — A runtime enforcement solution for your Kubernetes cluster  
Language: Go · licence: Apache-2.0 · topics: ebpf, kubernetes, kubernetes-security, policy-as-code, runtime-security · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Kubewarden Runtime Enforcer
Kubewarden Runtime Enforcer is a Kubernetes security tool that uses eBPF
(Extended Berkeley Packet Filter) to observe process executions in your
workloads and to enforce allow-list based security policies at the kernel
level.

It operates in three phases:

- **Learn** — observe process executions and generate a `WorkloadPolicyProposal`
 per workload.
- **Monitor** — report violations of an approved `WorkloadPolicy` without
 blocking them.
- **Protect** — block executions that violate the policy allow-list.

The project is in Beta. The design documents are in the
RFCs.

## Installation
Runtime Enforcer is deployed with a Helm chart. The chart is published at
https://charts.kubewarden.io.

The chart needs Kubernetes 1.31 or later. The nodes must run containerd or
CRI-O with NRI (Node Resource Interface) enabled. See
Compatibility
for the kernel and runtime requirements.

The chart needs cert-manager and the
cert-manager-csi-driver
in the cluster. The
Quick Start
shows how to install them.

The chart does not deploy an OpenTelemetry collector. The controller and the
agent export metrics and violation events to a collector that you deploy. To
turn on the export, set `global.otel.endpoint`.

```sh
helm repo add kubewarden https://charts.kubewarden.io
helm repo update
helm install runtime-enforcer kubewarden/runtime-enforcer \
 --namespace runtime-enforcer \
 --create-namespace \
 --wait
```

After installation, ensure all pods are running:

```sh
kub
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.45416373014450073}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 81. [am01 · ambiguous] go

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: the Go programming language (libraries/tools/learning resources), the board game Go. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**nurf-ai/ai** — Multimodal AI Go module with realistic cost tracking, not just tokens.  
Language: Go · licence: MIT · topics: 3d-generation, agent, ai, cost-tracking, embeddings, generative-ai, go, golang, image-generation, llm, moderation, multimodal, realtime-voice, sst, system-one, text-to-audio, text-to-music, token-usage, tts, video-generation · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
Multimodal Go module for building across AI providers, with realistic cost tracking baked in, not just token counts.

From the obvious to the overlooked: chat, streaming, reasoning, tool use, structured output, decisions, embeddings, speech-to-text, text-to-speech, sound effects, music generation, realtime voice, moderation, image gen & editing, video gen, image-to-3D.

## Install
```bash
go get github.com/nurf-ai/ai
```

## Contributing

## Setup
```bash
git clone https://github.com/nurf-ai/ai.git
cd ai
go test ./...
```

## Testing
Unit tests (no API keys needed, runs in CI):

```bash
go test ./...
```

Integration tests (real API calls, run locally):

```bash
cp .env.test.tpl .env.test # fill in your API keys
go test -tags=integration -count=1 -json ./... | go run ./cmd/testmatrix
```

`.env.test` is loaded automatically via `godotenv` in `TestMain`. Only set the keys you have — providers with missing keys are skipped (`∅`).

`testmatrix` prints live progress with per-test token counts and cost, failure details, and per-provider cost totals to stderr:

```
 ✓ Anthropic/claude-haiku-4-5/Chat (1.8s) 800 tok_in, 80 tok_out, $0.0003
 ✓ OpenAI/gpt-4o-mini/Chat (1.2s) 500 tok_in, 50 tok_out, $0.0001
 ✓ OpenAI/gpt-4o-mini/Moderation (0.3s)
 ∅ Ollama

4 passed, 0 failed, 1 skipped

── cost ──
 Anthropic $0.0003 (800 tok_in, 80 tok_out, 200 tok_cached)
 OpenAI $0.0001 (500 tok_in, 50 tok_out)
 TOTAL $0.0004 (1300 tok_in, 130 tok_out, 200 tok_cached)
```

> [!NOTE]
> The capability/
```

</details>

audit: sources {"semantic": {"rank": 21, "score": 0.7164595038069195}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 82. [me08 · metadata] HTTP client library in C++

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: HTTP client libraries. Relevant: networking libraries with HTTP support. Marginal: HTTP servers. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**kaycxx/http** — C++ HTTP client library using libcurl as its backend  
Language: C++ · licence: MIT · topics: cmake, cpp, cpp-library, cpp23, http, http-client, https, json, kaycxx, libcurl, multipart-form-data, networking, nlohmann-json, rest-client, streaming · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## http
C++ HTTP client library using libcurl as its backend.

[GitHub] | [API Documentation]

## Requirements
- C++23 compiler and standard library
- libcurl 8.13.0 or newer
- nlohmann/json 3.11.3 or newer
- Exception support

Building the unit tests additionally requires:

- cpp-httplib 0.17.0 or newer
- pkg-config

## Build From Source
```sh
cmake -B build
cmake --build build
```

A shared library is built by default. For a static build:

```sh
cmake -B build -D BUILD_SHARED_LIBS=OFF
cmake --build build
```

## Install
```sh
cmake --install build --prefix /tmp/root
```

If no prefix is specified, CMake installs to `/usr/local` by default on Unix systems.

## Development
Run all tests:

```sh
cmake --build build --target test
```

Generate API documentation with Doxygen:

```sh
cmake --build build --target apidoc
```

The generated HTML documentation is written to `build/apidoc/html/index.html`.

## Usage
Send a JSON document and parse the JSON response:

```cpp
kaycxx::http::client http_client{};
const auto response = http_client.post("https://example.com/echo", nlohmann::json{
 { "message", "Hello" }
});
const auto message = response.json().at("message").get<std::string>();
```

The guides below cover request bodies, streaming, headers, options, responses, and errors in detail.

CMake users consume the installed package with:

```cmake
find_package(kaycxx-http 0.2.0 CONFIG REQUIRED)
target_link_libraries(my-target PRIVATE kaycxx::http)
```

Non-CMake users can use pkg-con
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.5964392423629761}, "semantic": {"rank": 1, "score": 0.7889046685539851}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 83. [te17 · tech_discovery] WebAssembly runtime

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: Wasm runtimes/VMs. Relevant: Wasm toolchains or embedding SDKs. Marginal: apps compiled to Wasm.

**animu-sphere/usd-geospatial-runtime** — A reproducible OpenUSD runtime for point clouds, GeoTIFF, and remote geospatial assets.  
Language: C++ · licence: Apache-2.0 · topics: 3d, copc, geospatial, geotiff, gis, las, laz, openstrata, openusd, point-cloud, runtime, usd · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## OpenUSD Geospatial Runtime
An immutable OpenStrata composition of OpenUSD 26.08, the HTTP resolver,
point-cloud FileFormat plugins, and the GeoTIFF FileFormat plugin.

## v0.1.0
The first release targets Windows x86_64, MSVC 14.3, and host Python 3.13. The
composition manifest and lock pin seven independently published component
artifacts by both their OpenStrata archive digest and OCI manifest digest.

- Runtime identity: `sha256:904b8c12be5668fde17eda3f49c22b5cc30a253a5ffd3cf851d136ea7457f6bc`
- Composed artifact: `sha256:e0bc2fb1c6da23e8e3c722eefd6e6b0623aa7c0d0679e41e30a82152e61e1c62`
- OCI: `oci://ghcr.io/animu-sphere/usd-geospatial-runtime@sha256:182e5382cd5096a1f223f6ea65fbd1460d2fc249d68accf6e9f83281404ec3f3`

The composed artifact carries an SPDX SBOM and in-toto provenance. A pull into
an empty OST registry verified the OCI digest, archive digest, file inventory,
SBOM, provenance, archive safety, and artifact kind before reconstruction.

## Reproduce the composition
OpenStrata v0.22.8 or newer is required.

```powershell
ost runtime compose targets/windows-x86_64-msvc143-py313/composition.toml `
 --lock targets/windows-x86_64-msvc143-py313/lock.json --locked --output .local/composed
python tools/accept.py --composition .local/composed `
 --output .local/evidence
```

To consume the already composed artifact:

```powershell
ost artifact pull `
 oci://ghcr.io/animu-sphere/usd-geospatial-runtime@sha256:182e5382cd5096a1f223f6ea65fbd1460d2fc249d68accf6e9f83281404ec3f3
```

</details>

audit: sources {"lexical": {"rank": 6, "score": 0.388192355632782}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 84. [co13 · contribution] Java library accepting first-time contributors

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**lisa-analyzer/lisa** — 📚 A modular and easy to use Library for Static Analysis aiming at multi-language analysis  
Language: Java · licence: MIT · topics: abstract-interpretation, analysis, analyzer, cybersecurity, formal-methods, java, lisa, program-verification, static-analysis, static-analyzer, static-analyzers · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
---

LiSA (Library for Static Analysis) aims to ease the creation and implementation of static analyzers based on the Abstract Interpretation theory.
LiSA provides an analysis engine that works on a generic and extensible control flow graph representation of the program to analyze. Abstract interpreters in LiSA are built
for analyzing such representation, providing a unique analysis infrastructure for all the analyzers that will rely on it.

Building an analyzer upon LiSA boils down to writing a parser for the language that one aims to analyze, translating the source code or the compiled code towards
the control flow graph representation of LiSA. Then, simple checks iterating over the results provided by the semantic analyses of LiSA can be easily defined to translate
semantic information into warnings that can be of value for the final user.

For more information, documentation and useful guides, refer to the project website!

## Contributing
LiSA is developed and maintained by the Software and System Verification (SSV) group @ Università Ca' Foscari in Venice, Italy.
External contributions are always welcome! Check out our contributing guidelines for information on how to contribute to LiSA.

## Snapshots
The snapshot of the last commit of the `master` branch is always available on GitHub Packages. Be aware that you will need a personal access token to use packages as server for resolving dependencies. You can refer to the official GitHub guide for Maven or Gradle for more 
```

</details>

audit: sources {"semantic": {"rank": 9, "score": 0.6949825468669816}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 85. [ki05 · known_item] the Jenkins role strategy plugin

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly jenkinsci/role-strategy-plugin. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**MaxoPerf/load-testing-plugins** — Open-source plugins for Apache JMeter, k6, Gatling and Locust by MaxoPerf  
Language: Java · licence: Apache-2.0 · topics: anthropic, gatling, gatling-plugin, grpc, jmeter, jmeter-plugin, jmeter-plugins, k6, k6-extension, llm, load-testing, locust, locust-plugin, oauth2, openai, performance-testing, xk6 · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## MaxoPerf load-testing plugins
Apache-2.0 plugins for Apache JMeter, k6, Gatling and Locust. They work without
MaxoPerf: no telemetry, no phone-home.

| Directory | Plugin |
| --- | --- |
| `locust/live-control` | Change users, pause state and properties of a running test, for Locust |
| `gatling/live-control` | Change users, throughput and properties of a running test, for Gatling |
| `locust/llm` | LLM streaming (TTFT, tokens) for Locust |
| `k6/llm` | LLM streaming for k6 |
| `jmeter/llm` | LLM streaming for Apache JMeter |
| `gatling/llm` | LLM streaming for Gatling |
| `jmeter/oauth2` | OAuth2 flows for Apache JMeter |
| `k6/oauth2` | OAuth2 flows for k6 |
| `locust/grpc` | gRPC for Locust |
| `gatling/grpc` | gRPC for Gatling |

Each directory has its own README with install steps, an example and the supported
tool versions. Downloads are attached to this repository's GitHub releases, with
`SHA256SUMS`.

Shared contracts are in `specs/`; the mock server every plugin is tested
against is in `testkit/`.

To run these tools at scale, see MaxoPerf.

Licensed under Apache-2.0; see NOTICE.
```

</details>

audit: sources {"lexical": {"rank": 21, "score": 0.4493182599544525}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 86. [am04 · ambiguous] lightweight server

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: small HTTP/web servers, lightweight application servers or game servers, minimal home servers. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**coredeskdev/woodpecker-ci-mcp-server** — MCP (Model Context Protocol) server for Woodpecker CI — let Claude & other AI assistants read pipelines, workflows, steps and decoded build logs. Zero-dependency, single-file, stdio.  
Language: JavaScript · licence: MIT · topics: ai, anthropic, build-logs, ci-cd, claude, claude-code, devops, llm-tools, mcp, mcp-server, model-context-protocol, pipeline, woodpecker, woodpecker-ci · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Woodpecker CI MCP Server
> A **Model Context Protocol (MCP) server for Woodpecker CI** — let AI assistants like **Claude**, **Claude Code**, **Cursor**, and any MCP-compatible client read your CI pipelines, inspect workflows and steps, and pull decoded build logs to debug failures.

**Keywords:** Woodpecker CI, MCP server, Model Context Protocol, CI/CD, pipeline logs, build logs, Claude, Claude Code, Anthropic, AI DevOps assistant, LLM tools, continuous integration.

---

## Requirements
- **Node.js ≥ 18** (uses the built-in global `fetch`)
- A **Woodpecker Personal Access Token** (see below)

## Installation
Clone the repo (or copy `server.mjs` anywhere — it has no dependencies to install):

```bash
git clone https://github.com/coredeskdev/woodpecker-ci-mcp-server.git
```

## Manual smoke test
```bash
WOODPECKER_URL=https://your-woodpecker.example.com \
WOODPECKER_TOKEN=your-token \
node server.mjs
# then paste an MCP initialize frame on stdin, or just rely on your MCP client.
```

## What it does
This is a tiny, **single-file, zero-dependency** MCP server that wraps the Woodpecker CI REST API. Once connected, your AI assistant can answer questions like:

- "Why did the latest pipeline on `main` fail?"
- "Show me the logs for the failed lint step in pipeline #2105."
- "List the last 20 pipelines for repo 1 and tell me which ones are red."

It speaks MCP over **stdio**, uses only the built-in `fetch` from Node 18+, and reads its configuration from two environment variables
```

</details>

audit: sources {"lexical": {"rank": 29, "score": 0.36949941515922546}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 87. [me03 · metadata] Python data validation library under a permissive license

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: data/schema validation libraries. Relevant: data quality or parsing libraries with validation. Marginal: form validation in web frameworks. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**WinterFramework/winter** — Web Framework with focus on python typing, dataclasses and modular design  
Language: Python · licence: MIT · topics: library · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Winter
Web Framework with focus on python typing, dataclasses and modular design

## Installation
```
pip install winter
```

## Main features
* Declarative API
* Built around python type annotations
* Dataclasses can be used as request and response body
* Automatic request validation based on types
* Automatic OpenAPI (swagger) documentation generation
* Dependency injection
* Exception handling without boilerplate in accordance with RFC 7807

## Architecture
Package structure and layer rules: docs/architecture.md.

## Upgrading
- Upgrading to Winter 34
- Upgrading to Winter 33

## How to use
Check out Getting Started project for more information

## Hello world
```python
import winter.web

class HelloWorld:
 @winter.web.route_get('/hello/')
 def hello(self) -> str:
 return 'Hello, world!'
```

To use it with Django, in `urls.py`:
```python
import some_package
import winter.django
import winter.web

app = winter.web.WebApplication(modules=[some_package])
urlpatterns = [
 *winter.django.create_urls(app),
]
```

## Todo list CRUD example:
```python
from http import HTTPStatus
from typing import List
from typing import Optional

import winter.web
import winter.web
from dataclasses import dataclass
from winter.pagination import Page
from winter.pagination import PagePosition

@dataclass
class NewTodoDTO:
 todo: str

@dataclass
class TodoUpdateDTO:
 todo: str

@dataclass
class TodoDTO:
 todo_index: int
 todo: str

@winter.web.problem(status=HTTPStatus.NOT_FOUND)
class NotFound
```

</details>

audit: sources {"semantic": {"rank": 16, "score": 0.658007783291415}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 88. [co13 · contribution] Java library accepting first-time contributors

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**aristonis/diwan-database** — Laravel's database layer, ported to Java 17 and Android: query builder, schema, migrations and Eloquent-style models. SQLite and PostgreSQL, no runtime dependencies.  
Language: Java · licence: MIT · topics: active-record, android, database, eloquent, java, java17, jdbc, laravel, migrations, orm, postgresql, query-builder, schema-builder, sqlite · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Diwan Database
Diwan Database is a database layer for Java. It uses Java's own idioms (`Optional`,
`java.time`, try-with-resources, unchecked exceptions).

It covers a connection with nested transactions and savepoints, a schema builder, a query builder,
migrations, and models with relations. It has no runtime dependency.

## Quick start
```java
// Configuration names the driver, so this code never imports a SQLite or PostgreSQL class.
DatabaseManager manager = DatabaseManager.builder()
 .config(DatabaseConfig.from(MapConfigSource.of(Map.of(
 "database.default", "main",
 "database.connections.main.driver", "sqlite",
 "database.connections.main.database", "app.db"))))
 .connector(new SQLiteConnector())
 .build();

// Migration: run what is pending, one transaction per migration.
manager.migrator("main").add(new CreateUsersTable()).build().run();

// Query builder.
QueryFactory db = manager.query();
db.table("users").insert(Map.of("email", "ada@example.com"));
Rows rows = db.table("users")
 .where("email", "like", "%@example.com")
 .orderByDesc("id")
 .get();

// Model: one class per table, no reflection or annotations.
public final class User extends Model {
 public static final ModelQuery<User> query = ModelQuery.of(User.class, User::new);

 @Override
 protected List<String> fillable() {
 return List.of("name", "email");
 }
}
User ada = User.query.on(db).create(Map.of("name", "Ada", "email", "ada@example.com"));
```

Switching to PostgreSQL changes the `driver` and adds a 
```

</details>

audit: sources {"semantic": {"rank": 2, "score": 0.7028150848105409}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 89. [nl19 · nl_discovery] provision cloud infrastructure from code

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: infrastructure-as-code frameworks/tools. Relevant: IaC modules/providers. Marginal: deployment scripts for one service.

**bjerkio/google-cloud-logger-slack** — Use Google Cloud Logger to push messages to Slack  
Language: TypeScript · licence: Apache-2.0 · topics: app, cloud-functions, cloud-run, fastify, fastify-plugin, gcl, google, handler, logger, logging, notifications, pubsub, pulumi, slack, stackdriver · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
Slack for Google Cloud Logging

 Transport messages (and objects) from Google Cloud Logging to Slack

 Quick Start Guide
 ·
 Request Feature
 ·
 Report Bug

---

**gcl-slack** consumes logs from Google Cloud Logger and forwards them to Slack.
Use this library to let your team know something happened in your app, an
exception is thrown or use the special [slack object] to turn structured logs to
well-formatted Slack messages.

## Contribute & Disclaimer
We love to get help 🙏 Read more about how to get started in
CONTRIBUTING 🌳

## :zap:   Features
- Supports Slack webhook and the Slack API ⚙️
- [Slack blocks] 📦
- Sends logs to Slack from all services in your project, including Kubernetes 📬

## :space_invader:   Usage
This project can be deployed using Docker or using Cloud Function (v1).
We recommend using Docker, hosted on Google Cloud Run from GitHub Container Registry.

```
docker pull ghcr.io/bjerkio/google-cloud-logger-slack:v3.1.0
```

You can find examples on how to deploy this project in the [examples] folder, there are both [terraform] and [pulumi] examples

If you want to use the Cloud Function, you can use the following command to
install it to your project:

```shell
▶ yarn add gcl-slack
```

You can deploy however you want, with Pulumi's [Callback
Function][pulumi-callback] or with Firebase CLI, see the [examples].

You'll need to configure a [sink] in order to make this work. The basic design
of this library, is that you'll create a [search query] which you add t
```

</details>

audit: sources {"lexical": {"rank": 22, "score": 0.4129256010055542}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 90. [nl19 · nl_discovery] provision cloud infrastructure from code

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: infrastructure-as-code frameworks/tools. Relevant: IaC modules/providers. Marginal: deployment scripts for one service.

**parag-labs/deploy-kit** — one command to deploy an llm app into any cloud or on-prem, secure by default  
Language: Java · licence: MIT · topics: devops, iac, infrastructure, kubernetes · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## DeployKit
**One command to deploy an LLM app into any customer environment.**

Forward Deployed Engineers waste days standing up an app in each customer's cloud or on-prem. DeployKit provisions a reference LLM app (like ledger-rag) into **local Kubernetes, Azure, or AWS** with **secure-by-default** settings - secrets management, TLS, and deny-all egress - and tears it down with one command.

## Quickstart
```bash
python -m deploykit.cli plan --target local
python -m deploykit.cli up --target azure --app ledgerrag
python -m deploykit.cli down --target aws --app ledgerrag
```

## Secure by default
Every plan runs security checks and **fails (non-zero exit) if you weaken them**:

```bash
python -m deploykit.cli plan --target aws --no-tls --allow-egress
# SECURITY WARNINGS:
# ! TLS disabled -- traffic would be unencrypted
# ! egress not restricted -- data exfil risk
# exit code 1
```

- **Secrets** auto-routed to the right backend per target (K8s Secret / Azure Key Vault / AWS Secrets Manager).
- **TLS** on by default.
- **Deny-all egress** network policy by default.

## Targets
| Target | Provisions | Secrets |
|--------|-----------|---------|
| `local` | kind/minikube + Helm | K8s Secret |
| `azure` | Container Apps (Bicep) | Key Vault |
| `aws` | ECS/Fargate (Terraform) | Secrets Manager |

Each target renders deterministic plans/manifests (testable without cloud creds); wire real `terraform apply` / `helm install` behind the same interface for production.

## Six-language 
```

</details>

audit: sources {"semantic": {"rank": 3, "score": 0.7310330341596163}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 91. [ki05 · known_item] the Jenkins role strategy plugin

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly jenkinsci/role-strategy-plugin. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**jenkinsci/role-strategy-plugin** — Jenkins Role-Strategy plugin  
Language: Java · licence: MIT · topics: authorization, jenkins, jenkins-plugin, security · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## About this plugin
The Role Strategy plugin is meant to be used from Jenkins to add a new role-based mechanism to manage users' permissions.
Supported features

* Creating **global roles**, such as admin, job creator, anonymous, etc., allowing to set Overall, Agent, Job, Run, View and SCM permissions on a global basis.
* Creating **item roles**, allowing to set item specific permissions (e.g Job, Run or Credentials) on Jobs, Pipelines and Folders.
* Creating **agent roles**, allowing to set agent specific permissions.
* Assigning these roles to users and user groups
* Extending roles and permissions matching via Macro extensions

## Installing and enabling the plugin
The Role Strategy plugin can be installed from any Jenkins installation connected to the Internet using the **Plugin Manager** screen.
Activate the Role-Based Strategy by using the standard _Manage Jenkins > Configure Global Security_ screen:

After the installation, the plugin can be configured using the _Role Management_ screen accessible from _Manage Jenkins_ .

## Configuring roles
You can define roles by using the _Manages Roles_ screen. It is possible to define global, item and agent specific roles.

* Global roles apply to any item in Jenkins and override *anything* you specify in the Item Roles. That is, when you give a role the
 right `Job/Read` in the Global Roles, then this role is allowed to read all Jobs, no matter what you specify in the Item Roles.
 Giving `Job/Create` in a global role will allow
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.7422428131103516}, "semantic": {"rank": 1, "score": 0.837292400858904}, "known_item": {"rank": null, "score": null}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 92. [nl09 · nl_discovery] sanitize HAR files and logs to remove tokens and personal data

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: redacts secrets/PII from HAR or log files. Relevant: general log/PII redaction tools. Marginal: secret scanners that only detect.

**mailerlite/mailerlite-go** — Go SDK for MailerLite  
Language: Go · licence: MIT · topics: sdk · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Installation
We recommend using this package with golang modules

```
$ go get github.com/mailerlite/mailerlite-go
```

## Send a test of an automation
```go
package main

import (
 "context"
 "log"

 "github.com/mailerlite/mailerlite-go"
)

var APIToken = "Api Token Here"

func main() {
 client := mailerlite.NewClient(APIToken)

 ctx := context.TODO()

 options := &mailerlite.TestAutomationOptions{
 Email: "test@example.com",
 }

 _, err := client.Automation.Test(ctx, "automation-id", options)
 if err != nil {
 log.Fatal(err)
 }
}
```

## Select an automation A/B test winner
```go
package main

import (
 "context"
 "log"

 "github.com/mailerlite/mailerlite-go"
)

var APIToken = "Api Token Here"

func main() {
 client := mailerlite.NewClient(APIToken)

 ctx := context.TODO()

 options := &mailerlite.SelectAbTestWinnerOptions{
 AbTestWinner: mailerlite.AutomationBranchAPath,
 }

 _, _, err := client.Automation.SelectAbTestWinner(ctx, "automation-id", "step-id", options)
 if err != nil {
 log.Fatal(err)
 }
}
```

## Get a list of subscribers
```go
package main

import (
 "context"
 "log"

 "github.com/mailerlite/mailerlite-go"
)

var APIToken = "Api Token Here"

func main() {
 client := mailerlite.NewClient(APIToken)

 ctx := context.TODO()

 listOptions := &mailerlite.ListSubscriberOptions{
 Limit: 200,
 Page: 0,
 Filters: &[]mailerlite.Filter{{
 Name: "status",
 Value: "active",
 }},
 }

 subscribers, _, err := client.Subscriber.List(ctx, listOptions)
 if err != nil {
 log
```

</details>

audit: sources {"lexical": {"rank": 6, "score": 0.6148707270622253}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 93. [co13 · contribution] Java library accepting first-time contributors

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**quisl-framework/QuISL-framework-java** — ⚛️ 👨‍💻 💥 A project based in Quantum Computing and Quantum Information Science. This project was built using Java and JUnit. The QuISL (Quantum Information Science Library) is a Java Library (or Toolbox/Framework), which will act as Simulator of this new technology, as also, will allow to build and study Quantum Circuits, Quantum Algorithms, among many others, using a Object-Oriented Language, such as Java Programming Language.  
Language: Java · licence: MIT · topics: algorithms, computer-architecture, computer-science, computing, framework, information, java, library, quantum, quantum-algorithms, quantum-computing, quantum-framework, quantum-information-science, quantum-library, quantum-mechanics, quantum-physics, quantum-toolbox, quist, science, toolbox · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Description
> A project based in **_Quantum Computing_** and **_Quantum Information Science_**. This project was built using **_Java_** and **_JUnit_**. The **_QuISL (Quantum Information Science Library)_** is a **_Java_** **_Library (or Toolbox/Framework)_**, _which will act as_ **_Simulator_** _of this new technology_, as also, _will allow to build and study_ **_Quantum Circuits_**, **_Quantum Algorithms_**, among many others, using a **_Object-Oriented Language_**, such as **_Java_** **_Programming Language_**.

## E-mails
* quantum.information.science@gmail.com

## E-mails
* ruben.andre.letra.barreiro@gmail.com
* r.barreiro@campus.fct.unl.pt
```

</details>

audit: sources {"lexical": {"rank": 8, "score": 0.4879559874534607}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 94. [am01 · ambiguous] go

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: the Go programming language (libraries/tools/learning resources), the board game Go. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**mailerlite/mailerlite-go** — Go SDK for MailerLite  
Language: Go · licence: MIT · topics: sdk · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Installation
We recommend using this package with golang modules

```
$ go get github.com/mailerlite/mailerlite-go
```

## Send a test of an automation
```go
package main

import (
 "context"
 "log"

 "github.com/mailerlite/mailerlite-go"
)

var APIToken = "Api Token Here"

func main() {
 client := mailerlite.NewClient(APIToken)

 ctx := context.TODO()

 options := &mailerlite.TestAutomationOptions{
 Email: "test@example.com",
 }

 _, err := client.Automation.Test(ctx, "automation-id", options)
 if err != nil {
 log.Fatal(err)
 }
}
```

## Select an automation A/B test winner
```go
package main

import (
 "context"
 "log"

 "github.com/mailerlite/mailerlite-go"
)

var APIToken = "Api Token Here"

func main() {
 client := mailerlite.NewClient(APIToken)

 ctx := context.TODO()

 options := &mailerlite.SelectAbTestWinnerOptions{
 AbTestWinner: mailerlite.AutomationBranchAPath,
 }

 _, _, err := client.Automation.SelectAbTestWinner(ctx, "automation-id", "step-id", options)
 if err != nil {
 log.Fatal(err)
 }
}
```

## Get a list of subscribers
```go
package main

import (
 "context"
 "log"

 "github.com/mailerlite/mailerlite-go"
)

var APIToken = "Api Token Here"

func main() {
 client := mailerlite.NewClient(APIToken)

 ctx := context.TODO()

 listOptions := &mailerlite.ListSubscriberOptions{
 Limit: 200,
 Page: 0,
 Filters: &[]mailerlite.Filter{{
 Name: "status",
 Value: "active",
 }},
 }

 subscribers, _, err := client.Subscriber.List(ctx, listOptions)
 if err != nil {
 log
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.5165919065475464}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 95. [co13 · contribution] Java library accepting first-time contributors

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**castle/castle-java** — Java bindings for Castle  
Language: Java · licence: MIT · topics: castle, fraud-detection, fraud-prevention, java, sdk · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Java SDK for Castle
**Castle analyzes user behavior in web and mobile apps to stop fraud before it happens.**

## Requirements
- **Java Version:** This SDK requires **Java 17** or higher, and is built and tested against Java 17, 21 and 25.

## Quickstart
When using Maven, add the following dependency to your `pom.xml` file:
```xml
 <dependency>
 <groupId>io.castle</groupId>
 <artifactId>castle-java</artifactId>
 <version>3.0.0</version>
 </dependency>
```

## Supported APIs
The SDK exposes the Castle API surface:

| Group | Methods |
| --- | --- |
| Scoring | `risk`, `filter`, `log` |
| Lists | `createList`, `list`, `listAllLists`, `searchLists`, `updateList`, `deleteList` |
| List items | `createListItem`, `createOrUpdateListItems`, `searchListItems`, `countListItems`, `getListItem`, `updateListItem`, `archiveListItem`, `unarchiveListItem` |
| Privacy | `requestUserData`, `deleteUserData` |
| Events | `eventsSchema`, `queryEvents`, `groupEvents` |
| Webhooks | `verifyWebhookSignature` |
| Secure mode | `secureUserID` |
| Generic | `get`, `post`, `put`, `delete` |

## Usage
See the documentation for how to use this SDK with the Castle APIs.

## Initialize the SDK
Go to the settings page of your Castle account and find your **API Secret**.

**Alt 1. Initialize using ENV variables**

On initialization the Castle SDK will look for the secret in the `CASTLE_API_SECRET` environment variable. If it is set, no options need to be passed to the initializer.

```java
Castle castle =
```

</details>

audit: sources {"lexical": {"rank": 12, "score": 0.4565109312534332}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 96. [co13 · contribution] Java library accepting first-time contributors

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**suk-ws/System-iCee** — 像是一个java应用程序框架一样的bot框架 | 新版配置文件!!~ | 开发文档正在等 ph-Bookshelf 的更新...吧应该是 | 进行测试/应用的discord服务器（关机状态..）/（新鲜出炉的海报（？）：  
Language: Java · licence: LGPL-2.1 · topics: bot, framework, java · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
一个 Java 平台上的 Bot 框架

~~亦或不只是 Bot 的框架~~

~~English~~
| *Chinese*

错误码表
| 核心程序文档
| 模块开发手册

~~iCommonBotsCee~~
| ~~iTgDcCee~~
| ~~iMiraiCee~~
| ~~Coeur-iCee~~
| ~~iScriptCee~~
| ~~iGradleCee~~

---

## 简介
System iCee 是一个 Sukazyo Workshop 计划中的跨聊天平台(和系统平台)的 bot 程序。

现在计划上，这个项目将不会再包括任何实际 bot 功能，而只是一个 bot 平台。
当年设计上的各种功能会以插件的形式建立新库 iXxxCee 之类的。

## About the image
The illustration on the poster image is Pixiv 72046240
, enm... i'm sorry that, i did not get permission but used it without permission.
If this is not appropriate, please contact sukazyo and sukazyo will remove it.

~~however, due to this is just an open source project, and i doesn't get any benefit from it, could the illustrator let go of sukazyo?~~

~~english text by Google Translate... yeah~~

## 开发计划
正在开发的内容
- [x] 配置文件
- [ ] ~~插件~~模块加载系统
- [ ] 生命周期
- [ ] 任务队列以及任务队列
- [ ] 命令接口优化

还要等一等...的内容
- [ ] CommonBot
- [ ] Telegram 支持
 - [ ] 有可能会做 osu!chat 的支持
 - [ ] 有可能会做 LINE ~~/ 开黑啦~~ 等支持
- [ ] 更加复杂~~好用~~灵活的启动逻辑

计划/考虑中的内容
- [ ] 以 hytrans 作为翻译规范
- [ ] 多语言的 JavaDoc 之类的（尽管很想但是相关资料很不好找）
- [ ] 自动构建一类的东西（目前看起来并不是那么的必要，而且这个东西配置起来极~麻烦，不过总之还是要有的）
- [ ] iGradleCee，用于 iCee 的~~插件~~外置模块开发环境（不确定是否需要，毕竟太远了，而且 Sukazyo 对此不了解，所以优先级很低）

## 开源许可
System iCee 暂时根据 LGPL 开源。

## 贡献指南
随便使用 pull-request / issue 即可。

不仅仅是切实的贡献，
Sukazyo 同样欢迎对还没做出来的功能或已经做出来的功能的功能建议，接口规范建议等等。

## 依赖的开源项目们
- [Apa2] Typesafe Config
HOCON 格式配置文件的 Java 工具类库
- [Apa2] log4j2
- [Apa2] Google Gson

- [Apa2] Resource Tools
```

</details>

audit: sources {"semantic": {"rank": 22, "score": 0.6827756398746583}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 97. [ki10 · known_item] stdlib numerical library for javascript

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly stdlib-js/stdlib. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**GleapSDK/JavaScript-SDK** — JavaScript and TypeScript SDK for Gleap, an Intercom alternative with AI customer support, live chat, in-app bug reporting and customer feedback.  
Language: JavaScript · licence: MIT · topics: ai-customer-support, ai-support, bug, bug-reporting, bugreports, bugtracker, bugtracking, customer-feedback, customer-support, feedback-button, feedback-widget, gleap, help-center, in-app-feedback, intercom-alternative, javascript, live-chat, sdk, session-replay, typescript · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Gleap JavaScript and TypeScript SDK
Add AI-native customer support, live chat, in-app bug reporting, a help center and surveys to websites and web apps using JavaScript or TypeScript with Gleap. Gleap is an Intercom alternative for software teams that connects customer conversations and feedback with product development.

SDK documentation · Website · Plans and pricing

## 🚀 Getting started
1.) Create a Gleap account and project. See the current plans and trial terms.

2.) Include the Gleap JS SDK within your apps.

## Installation via npm
Install the **Gleap** package via npm or yarn.
```
npm install gleap --save
```

Import the **Gleap** package.
```
import Gleap from 'gleap';
```

**TypeScript projects:** the package types the `<gleap-*>` elements for both React 18 and React 19. This requires `@types/react` 18.2.6 or newer (17.0.51+ / 16.14.41+ on older React lines). If you see errors like `Type '"span"' is not assignable to type 'ElementType'` after installing, run `npm i -D @types/react@latest`.

## 📖 Docs & Examples
Checkout our documentation for full reference: JavaScript SDK setup, code snippet and user identity.

## Initialize the SDK
Add the following code to initialize the Gleap JavaScript SDK. Replace "YOUR_PROJECT_ID" with your Project ID from the Gleap dashboard (**Settings → Project → General**). The Project ID was called "SDK key" or "API key" before; the value is the same and existing keys keep working.

```
Gleap.initialize("YOUR_PROJECT_ID");
// or: Glea
```

</details>

audit: sources {"lexical": {"rank": 29, "score": 0.3284754753112793}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 98. [te07 · tech_discovery] web framework in Rust

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: HTTP/web frameworks written in Rust. Relevant: Rust HTTP servers/routers. Marginal: web apps built with Rust.

**ZSeven-W/openpencil** — The world's first open-source AI-native vector design tool and the first to feature concurrent Agent Teams. Design-as-Code. Turn prompts into UI directly on the live canvas. A modern alternative to Pencil.  
Language: Rust · licence: MIT · topics: agent, agent-team, ai, claude, claude-code, codex, dsh-plugin, fimga, flutter, mcp, opencode, openpencil, pencil, react, react-native, rust, skill, ui, vibecoding, vibedesign · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
OpenPencil

 The world's first open-source AI-native vector design tool.

 Concurrent Agent Teams • Design-as-Code • Built-in MCP Server • Multi-model Intelligence

 English · 简体中文 · 繁體中文 · 日本語 · 한국어 · Français · Español · Deutsch · Português · Русский · हिन्दी · Türkçe · ไทย · Tiếng Việt · Bahasa Indonesia

Click the image to watch the demo video

## Why Rust
OpenPencil was rewritten from the ground up in **Rust** (#129). The rewrite is complete — the TypeScript + Electron editor was retired at `v0.7.5`, and the Rust workspace in this repo is the product: one native core that is dramatically smaller and faster, and runs on more platforms from a single codebase.

| | TypeScript + Electron (retired, `v0.7.5`) | Rust (today) |
| --------------------- | ---------------------------------------------- | ------------------------------------------------------------------- |
| **Desktop runtime** | Electron — bundles Chromium + Node.js | Native window (`winit` + GPU Skia), no browser engine |
| **Desktop footprint** | Full Chromium runtime per install | Single self-contained binary — **55.5 MB** |
| **Web payload** | JS + WASM bundle | **8.2 MB** wasm / **2.18 MB** gzip over the wire |
| **Rendering** | CanvasKit/Skia on web | One GPU-accelerated Skia backend on **every** target |
| **Memory** | JavaScript GC pauses | No GC — Rust ownership, predictable latency |
| **Codebase** | Web stack + Electron | One Rust workspace: editor · CLI · MCP · AI · codegen · Figma · Git |
| **Targets*
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.5575786828994751}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 99. [co08 · contribution] how to build from source and run the tests for a C++ graphics plugin

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**aws/aws-encryption-sdk-c** — AWS Encryption SDK for C  
Language: C · licence: Apache-2.0 · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## AWS Encryption SDK for C
The AWS Encryption SDK for C is a client-side encryption library designed to make it easy for
everyone to encrypt and decrypt data using industry standards and best practices. It uses a
data format compatible with the AWS Encryption SDKs in other languages. For more information on
the AWS Encryption SDKs in all languages, see the Developer Guide.

Also, see the API documentation for the AWS Encryption SDK for C.

Security issue notifications

See Support Policy for for details on the current support status of all major versions of this library.

## Building the AWS Encryption SDK for C with support for AWS KMS
We will demonstrate some simple build recipes for Linux, Mac, and Windows operating systems. These
recipes assume a newly installed system with default installs of dependency packages.

The Windows instructions install everything in your current directory (where you run the build process). To change the installation directory, see the Tips and Tricks section at the end of this README.

The AWS Encryption SDK for C can be used with AWS KMS, but it is not required. If you want to build
a minimal version of the ESDK without AWS KMS support, see "Minimal C build without AWS KMS support", below.

For best results when doing a build with AWS KMS integration, do not install aws-c-common directly.
Build and install the AWS SDK for C++, which will build and install aws-c-common for you (see the C++ SDK dependencies
 here). If
you install aws-c-common 
```

</details>

audit: sources {"lexical": {"rank": 29, "score": 0.6133145093917847}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 100. [te17 · tech_discovery] WebAssembly runtime

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: Wasm runtimes/VMs. Relevant: Wasm toolchains or embedding SDKs. Marginal: apps compiled to Wasm.

**rustclamp/runtime** — RustClamp Runtime: planned execution-environment component; no public contracts yet.  
Language: Rust · licence: Apache-2.0 · topics: framework, runtime, rust, rustlang · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## rustclamp-runtime
Runtime component of RustClamp:
synchronous task supervision and application lifecycle, with an optional Tokio
adapter. Base contracts contain no Tokio types and need no `async`. Companion
crate, not a standalone framework.

## Install
Rust 1.96.1+, edition 2024:

```toml
[dependencies]
rustclamp-runtime = "1"
```

Enable features as needed: `features = ["tokio"]`, `["signal"]` or `["config"]`.

## Development
```sh
cargo fmt --all -- --check
cargo clippy --offline --locked --all-targets --all-features -- -D warnings
cargo test --offline --locked --all-features
RUSTDOCFLAGS="-D warnings" cargo doc --offline --locked --no-deps --all-features
```

Coordinated checkout, architecture checks and release policy: see the
facade contributor guide.

## Example
```rust
use rustclamp_runtime::app::AppRunner;
use std::time::Duration;

// application/process ids come from rustclamp-core
let runner = AppRunner::new(application, process)
 .drain_timeout(Duration::from_secs(10))
 .service("worker", |shutdown| async move {
 shutdown.cancelled().await; // run until asked to stop
 Ok(())
 });
runner.run().await?; // returns on SIGINT/SIGTERM (feature `signal`)
```

## Main API
- **Supervision (no features):** `Supervisor`, `TaskDefinition`, `TaskKind`,
 `FailurePolicy`, `Supervision`, `TaskExit`, `TaskRuntime`, the deterministic
 `ManualRuntime`, and cooperative `CancellationToken` / `TaskContext`
 (awaitable `cancelled`).
- **`app::AppRunner` (`tokio`):** runs Core's `Init
```

</details>

audit: sources {"lexical": {"rank": 10, "score": 0.3504067063331604}, "semantic": {"rank": 10, "score": 0.6916384763940066}, "fuzzy_name": {"rank": 2, "score": 0.4000000059604645}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 101. [co08 · contribution] how to build from source and run the tests for a C++ graphics plugin

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**qualcomm/qhwi** — QHWI (Qualcomm Hardware Interface) is a modern, high performance graphics API abstraction library over multiple graphics backends  
Language: C++ · licence: BSD-3-Clause-Clear · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## QHWI
QHWI (Qualcomm Hardware Interface) is a modern, high performance graphics API abstraction library over multiple graphics backends: *Vulkan* and *DirectX 12*. Its primary use case is to support programming the GPU through a simplified, common interface.

## Motivation
- QHWI is used internally at Qualcomm to support various other projects such as 3D rendering engines, etc.
- QHWI provides several benefits, including:
 - Support the latest features and extensions, especially Qualcomm extensions
 - Measure and communicate performance benefits of extensions and optimization techniques
 - Provide sample code that demonstrates best practices for Adreno GPUs
 - Prototype / test experimental extensions

## Dependencies
QHWI is lightweight, with minimal dependencies.

It has the following required dependencies:

- *qre*
 - Various data structures and support functions optimized for real-time graphics applications
 - allocates memory on stack (StaticVector) for optimal performance
 - SIMD-optimized math functions (NEON / SSE)

- *d3dx12*
 - Provides a utility header for d3d12
 - Required only when D3d12 backend is enabled

In addition, it has the following optional dependencies:

- *glfw*
 - Optional window backend for Windows, Linux, and Mac OS
 - Provides a common abstraction API for creating windows
 - The qhwi_test app uses GLFW to support rendering onscreen
 - This is also used by the examples
- *OpenXR*
 - Supports VR rendering

## Building

## Windows Build Instructions

```

</details>

audit: sources {"semantic": {"rank": 2, "score": 0.6897849338349437}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 102. [te07 · tech_discovery] web framework in Rust

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: HTTP/web frameworks written in Rust. Relevant: Rust HTTP servers/routers. Marginal: web apps built with Rust.

**yawn-rs/yawn** — A full-stack web framework for Rust.  
Language: Rust · licence: Apache-2.0 · topics: frontend, fullstack, reactive, rsx, rust, signals, ssr, wasm, web-framework, webassembly · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
A full-stack web framework for Rust: .rsx components, fine-grained reactivity, server-side rendering.

 Examples ·
 .rsx guide ·
 Router ·
 Reactivity ·
 Editors ·
 Benchmarks

```rust
// src/counter.rsx
component Counter() {
 let count = signal(0i32);
 let double = memo(move || count.get() * 2);

 view {
 <button on:click={move || count.update(|c| *c += 1)}>"Clicked {count} times"</button>
 <p>"double = {double}"</p>
 if count.get() >= 10 { <p>"that's a lot"</p> }
 }
}
```

Components are written in `.rsx`: ordinary Rust next to declarative markup. The build step turns
them into plain Rust files you can read.

> **Early stage.** The core works, but APIs will change and a few pieces are still missing (see
> Status).

## Quick start
You need Rust with the `wasm32-unknown-unknown` target. `yawn` uses the `wasm-bindgen` CLI on your
`PATH` when it matches the project, and otherwise downloads the matching release once into a cache.

```sh
rustup target add wasm32-unknown-unknown
cargo binstall yawn-cli # the `yawn` command; `cargo install yawn-cli` compiles it instead

yawn new my-app --tailwind
cd my-app
yawn dev # http://127.0.0.1:3000
```

| command | does |
|---|---|
| `yawn dev` | builds the client and the server, serves, watches, reloads (`--port` picks the port) |
| `yawn build` | production build into `dist/`; run the binary from there (`--static` writes HTML for a static host into `dist/public`) |
| `yawn new <dir>` | creates a project (`--tailwind` turns Tailwind on); `y
```

</details>

audit: sources {"semantic": {"rank": 2, "score": 0.7570585399690369}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 103. [ty10 · typo] rust web framwork

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Same as te07: Highly relevant: web frameworks written in Rust; Relevant: Rust HTTP servers/routers; Marginal: Rust web apps.

**wyziedevs/wisp** — A fast, fun web framework for Rust.  
Language: Rust · licence: MIT · topics: blazingly-fast, framework, full-stack, reactive, rust, webdevelopment · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
Wisp

A fast, fun web framework for Rust.

 Docs ·
 Quick Start ·
 Tutorial ·
 Benchmarks ·
 Blog ·
 Discord

File routes, `.wisp` templates compiled to Rust, form actions that work without JavaScript, and one binary to deploy. A folder is a URL, and its `+page.wisp` is the page: a short block of Rust that loads data and handles forms, then markup. The whole app, styles and static files included, becomes one small binary.

## Why Wisp
- **Fast.** A route pays only for the features it uses, and a change that touches the request path is checked by an instructions-per-request A/B before it lands.
- **Cheap to write.** The small test app takes 476 tokens in Wisp against 1,043 in Nuxt, 2.2x to 3.9x across the stacks measured. See Tokens for the method and the apps measured.
- **Durable.** Fast paths are proven at startup and fall back, and a panic in a handler is caught and answered as a 500. There is no unsafe code outside the Linux I/O drivers and the edge exports.
- **Flexible.** Forms, JSON APIs, uploads, signed cookies, hooks and components. Wisp gives you tools, not an auth or database layer.

## Quick Start
You need Rust 1.88 or later.

```sh
cargo install wisp-web
wisp new my-app
cd my-app
wisp dev
```

Then open http://127.0.0.1:3000. The Quick Start walks through the first page, and the Tutorial builds a small app with a form and a table.

## Contributing
Issues and pull requests are welcome. Read CONTRIBUTING.md and the design rules in CLAUDE.md first: speed, then token
```

</details>

audit: sources {"semantic": {"rank": 1, "score": 0.7700895530039148}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 104. [co08 · contribution] how to build from source and run the tests for a C++ graphics plugin

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**animu-sphere/usd-gltf-plugins** — OpenUSD file format plugins for glTF 2.0 and GLB.  
Language: Python · licence: Apache-2.0 · topics: 3d, computer-graphics, cpp, data-exchange, fastgltf, file-format-plugin, glb, gltf, gltf2, interoperability, ktx2, materialx, openusd, pbr, usd, usd-plugin · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## OpenUSD glTF Plugins
**Open glTF and GLB files directly as OpenUSD stages.**

## Overview
An OpenUSD file format plugin for reading
Khronos glTF 2.0 (`.gltf` and `.glb`)
directly in usdview and other OpenUSD tools. It recreates
supported scene hierarchies, meshes, materials and textures, cameras, lights,
animation, skinning and morph targets using standard USD schemas, with no
custom USD schema or imaging plugin required.

An independent OpenStrata Project
repository, powered by fastgltf. Some features are experimental and appearance
depends on the renderer; see the
capability matrix for supported features
and limitations.

## Quick start
Build and install the plugin with CMake 3.22 or newer, a C++20 compiler, and an
OpenUSD development installation with its Python modules. fastgltf and its
dependencies are vendored; CMake does not download them.

```sh
cmake -S . -B build -DCMAKE_PREFIX_PATH=<openusd-prefix>
cmake --build build --config Release
cmake --install build --config Release --prefix <install-prefix>
```

Set `PXR_PLUGINPATH_NAME` to
`<install-prefix>/plugin/resources/usdGltfFileFormat` so OpenUSD can discover
the installed plugin. Then open a model in usdview:

```sh
usdview path/to/model.glb
```

Or open it from Python:

```python
from pxr import Usd

stage = Usd.Stage.Open("model.glb")
print(stage.GetDefaultPrim().GetPath()) # /Root
```

See the development guide for other build and test
workflows.

## Contributing
See the contributing guide and the
Code of Con
```

</details>

audit: sources {"semantic": {"rank": 27, "score": 0.6686560719757423}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 105. [ki05 · known_item] the Jenkins role strategy plugin

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly jenkinsci/role-strategy-plugin. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**hyper-mcp-rs/hyper-mcp** — 📦️ A fast, secure MCP server that extends its capabilities through WebAssembly plugins.  
Language: Rust · licence: Apache-2.0 · topics: ai, extism, llm, mcp, mcp-server, oci · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## hyper-mcp
A fast, secure MCP server that extends its capabilities through WebAssembly plugins.

## What is it?
hyper-mcp makes it easy to add AI capabilities to your applications. It works with Claude Desktop, Cursor IDE, and other MCP-compatible apps. Write plugins in your favorite language, distribute them through container registries, and run them anywhere - from cloud to edge.

## Installation

## Prerequisites
**cosign** — required for loading plugins from OCI registries (`oci://` URLs).

hyper-mcp verifies the cryptographic signature of every OCI plugin before loading it to ensure the plugin has not been tampered with and comes from a trusted source. This verification is performed by shelling out to the cosign CLI, which must be installed and available on your `PATH`.

Install cosign by following the official instructions: **https://docs.sigstore.dev/cosign/system_config/installation/**

> **Note:** If you only use `file://`, `http://`, `https://`, or `s3://` plugin URLs, cosign is not needed. You can also bypass signature verification for OCI plugins by setting `insecure_skip_signature: true` in your config or the `HYPER_MCP_INSECURE_SKIP_SIGNATURE=true` environment variable, but this is **not recommended** for production use.

## Install from Homebrew
hyper-mcp is published on Homebrew for macOS and Linux in two places:

**Homebrew core** — no tap setup required:

```sh
brew install hyper-mcp
```

**Our own tap (`hyper-mcp-rs/tap`)** — bumped automatically on every
```

</details>

audit: sources {"lexical": {"rank": 25, "score": 0.4410587549209595}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 106. [te07 · tech_discovery] web framework in Rust

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: HTTP/web frameworks written in Rust. Relevant: Rust HTTP servers/routers. Marginal: web apps built with Rust.

**quvyta/framework** — A Rust framework for terminal applications: a runtime, widgets, themes, icons and language files, where shape comes from colour.  
Language: Rust · licence: MIT · topics: cli, framework, ratatui, rust, terminal, tui, user-interface, widgets · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Quvyta framework
**quvyta-framework** is a Rust framework for terminal applications: themes, icons, language
files, mouse and keyboard handling come built in, and shape comes from colour, not from box
characters. It was started for Quvyta's own applications and is open source under the MIT licence.
API documentation: https://docs.rs/quvyta-framework.

Try every component in your terminal, then add the library to a project:

```sh
cargo install quvyta-framework-showcase # then run `qframe`
cargo add quvyta-framework # the library, imported as `qframe`
```

## Why qframe
- You write data, a `view` that draws it and an `update` that changes it; the runtime owns the
 event loop, focus, hover, mouse hit areas, animation timing and redraws only when something changed.
- Themes, icon sets (Nerd Font, Unicode, ASCII), language files and key maps are plain TOML files,
 with built-in defaults, so an application looks and reads right before it ships any of its own.
- A test harness drives the same application with keys and clicks and reads the screen as text,
 without a terminal; the still pictures on this page are drawn from such test screens.

The project is young (0.1) and the API will still change. It is developed and tested on Linux.

## What is included
The showcase has a page for each of these, with a live demo, its code, a guide and a reference.
The full list, with design notes, is `crates/showcase/CATALOG.toml`.

- **Controls and forms:** button, text input, text area, numbe
```

</details>

audit: sources {"lexical": {"rank": 11, "score": 0.4374028444290161}, "fuzzy_name": {"rank": 2, "score": 0.4545454680919647}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 107. [am01 · ambiguous] go

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: the Go programming language (libraries/tools/learning resources), the board game Go. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**EZXLabs/ezcapsolver-go** — Go SDK for EzCaptchaSolver  
Language: Go · licence: Apache-2.0 · topics: captcha, captcha-solving-go, ezcaptcha, ezxlabs, hcaptcha-slover, recaptcha-slover, sdk, sdk-go · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
EZCaptchaSolver Go SDK

 🌐 Official website  ·
 📚 EZCaptchaSolver API reference  ·
 🧪 Examples  ·
 🧩 Captcha Types

English  ·  简体中文

---

The EZCaptchaSolver Go SDK is an open-source Go client maintained by EZXLabs for its CAPTCHA recognition task API. It provides typed requests and a context-aware client for the supported task types below; the module also includes a TLS forwarding task that does not solve CAPTCHAs. For the wider SDK family, see the EZCaptchaSolver SDK product page; for HTTP request and response fields, see the EZCaptchaSolver API reference; for Go usage, see the examples in this repository.

## 🧩 Supported Captcha Types
Captcha task types come in a synchronous and an asynchronous form:

- Synchronous: the request blocks after the task is created and returns once the task is done.
- Asynchronous: creating the task returns a task ID, and the result is fetched later by polling that ID. This suits captcha types that take a while to solve.

A captcha type can support both forms at once, and almost every type supports the synchronous one. A few types are asynchronous only.

## 📦 Installation
```bash
go get github.com/EZXLabs/ezcapsolver-go
```

Requires Go 1.26+.

## 🚀 Quick Start
Replace `YOUR_API_KEY` with your client key. When no key is passed explicitly, the client reads `EZCAPSOLVER_API_KEY` from the environment.

For the complete API flow, see the CAPTCHA quick start.

```go
package main

import (
 "context"
 "fmt"
 "log"

 "github.com/EZXLabs/ezcapsolver-g
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.5134003162384033}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 108. [co08 · contribution] how to build from source and run the tests for a C++ graphics plugin

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**GACWR/OpenUBA** — A robust, and flexible open source User & Entity Behavior Analytics (UEBA) framework used for Security Analytics. Developed with luv by Data Scientists & Security Analysts from the Cyber Security Industry. [BETA]  
Language: Python · licence: Apache-2.0 · topics: analytics, anomaly-detection, cybersecurity, datascience, elasticsearch, elk, fastapi, information-security, machine-learning, nodejs, react, security, siem, sklearn, spark, tensorflow, threathunting, uba, ueba, user-behaviour · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Open User Behavior Analytics (v0.0.2)
A robust, flexible, and lightweight open source User & Entity Behavior Analytics (UEBA) framework used for Security Analytics. Developed with luv by Data Scientists & Security Analysts from the Cyber Security Industry.

| Status | Badge | Status | Badge |
| --- | --- | --- | --- |
| `Build` | | `License` | |
| `Issues` | | `Closed Issues` | |
| `Pull Requests` | | `Last Commit` | |
| `Top Language` | | `Code Size` | |
| `Repo Size` | | `Contributors` | |
| `Stars` | | `Forks` | |
| `Releases` | | `Platform` | |
| `Python` | | `TypeScript` | |
| `FastAPI` | | `Next.js` | |
| `PostgreSQL` | | `Kubernetes` | |
| `Docker` | | `Spark` | |
| `Elasticsearch` | | `PRs Welcome` | |
| `Chat` | | | |

---

## Getting Started

## Prerequisites
| Requirement | Version |
| --- | --- |
| Docker | 20.10+ |
| kubectl | 1.25+ |
| Kind | 0.20+ |
| Node.js | 18+ |
| Python | 3.10+ |
| Make | any |

## Alternative: Local Development Mode
Run backend and frontend locally against a local Postgres (no Kubernetes):

```bash
make dev-postgres
make setup-backend
make dev-install-frontend
make dev
```

## Development

## Building Individual Images
```bash
make build-backend # backend api server
make build-frontend # next.js frontend
make build-operator # kubernetes operator
make build-runner-base # model runner base image
make build-runner-sklearn # sklearn runner
make build-runner-torch # pytorch runner
make build-runner-tf # tensorflow runner
make build-runner-
```

</details>

audit: sources {"lexical": {"rank": 27, "score": 0.6151233911514282}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 109. [ty09 · typo] terminal ui for postgress

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Highly relevant: TUI clients/monitors for PostgreSQL. Relevant: Postgres CLIs. Marginal: GUI Postgres clients.

**rlxai/term-pcl** — Fast terminal-based point-cloud visualization for Linux.  
Language: C++ · licence: BSD-3-Clause · topics: 3d-visualization, cli, debian-package, linux, maps, point-cloud, robolabs-ai, robotics, spatial-data, terminal-app, terminal-based, terminal-ui, visualization · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## term-pcl
> Fast terminal point-cloud visualization for Linux.

`term-pcl` is a native command-line point-cloud viewer that loads common point-cloud formats and renders them directly in the terminal with an interactive FTXUI interface. It is designed for quick inspection, remote-machine workflows, and large point-cloud navigation.

## Requirements
`term-pcl` is currently focused on Linux terminal environments. Source builds need:

- CMake 3.16 or newer
- A C++17 compiler
- PCL development libraries
- Git and CA certificates when using CMake's FTXUI fetch fallback
- Debian packaging tools only when building `.deb` packages

On Ubuntu/Debian:

```bash
sudo apt update
sudo apt install cmake g++ make libpcl-dev git ca-certificates
```

## Install

## Build a Debian package
```bash
sudo apt install debhelper-compat devscripts
DEB_BUILD_OPTIONS=nocheck dpkg-buildpackage -us -uc -b
sudo apt install ../term-pcl_0.1.0-1_*.deb
```

## Contributing
Contributions are welcome. See CONTRIBUTING.md for build, test, and pull request guidance.

## Highlights
- Native Linux CLI: install and run `term-pcl` as a system command.
- Common formats: `.pcd`, `.ply`, `.xyz`, `.xyzn`, `.xyzrgb`, and `.termcloud`.
- RGB rendering: PLY, PCD, and XYZRGB clouds can use stored per-point colors.
- Viewer color presets: RGB, elevation, x-axis, white, rainbow, turbo, viridis, heat, and grayscale.
- Large-cloud workflow: point budgets, voxel downsampling, profiling, reusable `.termcloud` indexes, hierarchical
```

</details>

audit: sources {"semantic": {"rank": 17, "score": 0.6637871275709458}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 110. [am04 · ambiguous] lightweight server

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: small HTTP/web servers, lightweight application servers or game servers, minimal home servers. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**turfbuild/turf** — Self-hosted, autonomous infrastructure-as-code tool, built on OpenTofu. Releases of the turf CLI and turf-mcp-server.  
Language: Go · licence: MPL-2.0 · topics: ai-agents, devops, infrastructure-as-code, mcp, mcp-server, opentofu, terraform · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## turf
An AI-powered infrastructure management CLI built on the **turf MCP
server** — the Terraform-compatible infrastructure engine built for AI
agents: full support for Terraform HCL and the module registry, driven by
an AI agent and governed by the plan. `turf` drives the server through
cagent to plan and apply changes against
any OpenTofu provider.

It is intended as a showcase: a small, readable example of how to wrap the
turf MCP server in a polished UX. The server is the product; this CLI is one
way to consume it. Here's the CLI in action:

## Install

## npx: the MCP server, in the agent you already use
```sh
npx -y @turfbuild/turf-mcp-server license accept # downloads Turf, about a minute, and accepts the terms
npx add-mcp@2 @turfbuild/turf-mcp-server --name turf -g
```

The first line downloads Turf here, in the terminal, and accepts the
Turf license terms (read them first), once, recording it in
`~/.turf/license.json`. The second registers `turf-mcp-server` with the agents on this machine:
Claude Code, Claude Desktop, Cursor, Codex, Gemini CLI and VS Code. It finds the ones you have,
lets you pick, and writes each entry (add-mcp is
Neon's open-source installer). The agent's first start is then quick. Then, in your agent:
`/turf:guide`.

It needs Node 18 or later, on macOS or Linux, arm64 or x64. The first start takes about a minute
(npm downloads about 180 MB and unpacks about 550 MB): let it happen in the terminal, as above,
not in your agent, where a client may 
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.4875623881816864}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 111. [nl09 · nl_discovery] sanitize HAR files and logs to remove tokens and personal data

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: redacts secrets/PII from HAR or log files. Relevant: general log/PII redaction tools. Marginal: secret scanners that only detect.

**cerberauth/jwtop** — JWT operations CLI and go library. Decode, verify, create, sign and try to exploit JSON Web Tokens.  
Language: Go · licence: MIT · topics: cli, cybersecurity, dast, go, golang, jwt, jwt-token, security-tools · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## JWTop
**A fast, developer-friendly JWT operations toolkit — decode, verify, create, sign, crack, and exploit JSON Web Tokens.**

---

JWTop is a CLI for working with JSON Web Tokens. It covers the full JWT lifecycle — decoding, verifying, creating, and signing tokens — plus a security-testing layer for probing and exploiting common JWT vulnerabilities. (It's also available as a Go library — see Library Usage at the end of this README.)

- **Inspect** — decode, diff, and verify tokens from the terminal, with human-readable claim descriptions and expiry status
- **Mint** — create, sign, and re-sign tokens, and generate signing keys/secrets for any supported algorithm
- **Attack** — built-in exploit primitives (alg=none, HMAC confusion, kid injection, JWK header injection, blank secret, null signature, psychic signature) and a server vulnerability scanner

> **Disclaimer:** The `exploit` and `crack` functionality is intended for authorised security testing, penetration testing, CTF competitions, and educational purposes only. Never test systems you do not own or have explicit written permission to test.

---

## Installation
**Using `go install`:**

```sh
go install github.com/cerberauth/jwtop@latest
```

**Using Docker:**

```sh
docker run --rm ghcr.io/cerberauth/jwtop decode $TOKEN
```

See Docker below for volume mounts, Compose, and CI usage.

**From source:**

```sh
git clone https://github.com/cerberauth/jwtop.git
cd jwtop
go build -o jwtop .
```

---

## Callback requi
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.6900699138641357}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 112. [ty09 · typo] terminal ui for postgress

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Highly relevant: TUI clients/monitors for PostgreSQL. Relevant: Postgres CLIs. Marginal: GUI Postgres clients.

**cantinc/ui** — (no description)  
Language: JavaScript · licence: MIT · topics: components, javascript, typescript, ui, ui-components, uikit · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Install
Stop the server and install `@cantinc/ui`

```bash
npm i @cantinc/ui
```

Then start again.

In the docs, you can find examples of components, you can copy any example and put into `src/index.tsx` file of your project (*clear `src` folder before*).

## Abstract
**CANT inc. UI** based on innet.

This is a library of UI components you can use with @innet/dom application.

## Start application
Create a new project with the next command in terminal console:

```bash
npx innetjs init my-app -t fe
```

*change `my-app` if you want to call it another way*

Go into my-app and run:

```bash
npm start
```

Go to localhost:3000 in your browser, and you can see default application.

## Styles
A big part of the library components has a `class` prop.

Provide the `class` as a string to add one.

```tsx
import innet from 'innet'
import dom from '@innet/dom'

import { Button } from '@cantinc/ui'

innet(
 <Button class='test'>
 Click me
 </Button>,
 dom,
)
```

Or provide an object of classes.

Keys are elements of a component or different states.

```tsx
import innet from 'innet'
import dom from '@innet/dom'

import { Checkbox } from '@cantinc/ui'

innet(
 <Checkbox
 class={{
 root: 'test-root',
 disabled: 'test-disabled',
 icon: 'test-icon',
 }}
 />,
 dom,
)
```

Values can be an array, string, or a function which returns them.

More information here html-classes.

```tsx
import innet from 'innet'
import dom from '@innet/dom'
import { State } from 'watch-state'

import { Button }
```

</details>

audit: sources {"lexical": {"rank": 19, "score": 0.3993730843067169}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 113. [me08 · metadata] HTTP client library in C++

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: HTTP client libraries. Relevant: networking libraries with HTTP support. Marginal: HTTP servers. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**vixcpp/requests** — A lightweight, dependency-free HTTP client for Vix.cpp.  
Language: C++ · licence: MIT · topics: http, requests, vixcpp · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Vix Requests
`vix::requests` is a lightweight HTTP client module for Vix.cpp.

It provides a Python `requests`-like API for C++:

```cpp
#include <vix/requests/requests.hpp>

#include <iostream>

int main()
{
 auto response = vix::requests::get("https://example.com/");

 response.raise_for_status();

 std::cout << response.status_code() << "\n";
 std::cout << response.text() << "\n";
}
```

## Quick start
```cpp
#include <vix/requests/requests.hpp>

#include <iostream>

int main()
{
 try
 {
 const auto response =
 vix::requests::get("https://example.com/");

 std::cout << response.status_code() << "\n";
 std::cout << response.reason() << "\n";
 std::cout << response.text() << "\n";

 response.raise_for_status();

 return 0;
 }
 catch (const vix::requests::RequestException &error)
 {
 std::cerr << "request error: " << error.what() << "\n";
 return 1;
 }
}
```

Run it with Vix:

```bash
vix run examples/simple_get.cpp
```

## Build with Vix
Build the module:

```bash
vix build
```

Build in release mode:

```bash
vix build --preset release
```

Build all targets, including tests and examples:

```bash
vix build --build-target all
```

Clean and rebuild:

```bash
vix build --clean
```

Show detailed Vix output:

```bash
vix build -v
```

Show raw CMake/Ninja output when debugging:

```bash
vix build --cmake-verbose
```

## Build options
You can pass CMake options after `--`.

Build with tests enabled:

```bash
vix build --build-target all -- -DVIX_REQUESTS_BUILD_TESTS=ON
```

```

</details>

audit: sources {"lexical": {"rank": 10, "score": 0.3561322093009949}, "semantic": {"rank": 2, "score": 0.7655180464530604}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 114. [ki05 · known_item] the Jenkins role strategy plugin

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly jenkinsci/role-strategy-plugin. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**jenkinsci/gradle-plugin** — Jenkins gradle plugin  
Language: Java · licence: MIT · topics: jenkins, jenkins-gradle-plugin · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
:imagesdir: plugin/images
:thumbnail: width=80%,align="center"

= Jenkins Gradle Plugin

image:https://img.shields.io/jenkins/plugin/v/gradle.svg[Jenkins Plugin,link=https://plugins.jenkins.io/gradle]
image:https://img.shields.io/github/release/jenkinsci/gradle-plugin.svg?label=changelog[link="https://github.com/jenkinsci/gradle-plugin/releases/latest"]
image:https://img.shields.io/jenkins/plugin/i/gradle.svg?color=blue[Jenkins Plugin Installs,link=https://plugins.jenkins.io/gradle]

== Description

This plugin adds http://www.gradle.org/[Gradle] Support to Jenkins.
http://www.gradle.org/[Gradle] is managed as another tool inside Jenkins (the same way as Ant or Maven), including support for automatic installation and a new build step is provided to execute Gradle tasks.

It also detects any https://gradle.com/build-scans/[Develocity] Build Scan publications to provide an enhanced job summary for each Gradle or Maven build invocation that occurred during the job.

You can have the https://docs.gradle.com/enterprise/gradle-plugin/[Develocity Gradle plugin] and the https://docs.gradle.com/enterprise/maven-extension/[Develocity Maven extension] automatically injected into your Gradle and Maven builds.
See <> for more details.

== Configuration

Gradle configuration is performed in the *Configure System* (before Jenkins 2.0) or *Global Tool Configuration* (starting in Jenkins 2.0).
In both cases these options reside in the *Manage Jenkins* section.

In the *Gradle* section provide
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.6494976282119751}, "semantic": {"rank": 4, "score": 0.6826655254365547}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 115. [nl19 · nl_discovery] provision cloud infrastructure from code

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: infrastructure-as-code frameworks/tools. Relevant: IaC modules/providers. Marginal: deployment scripts for one service.

**openyard-cloud/vetcode** — Security check an AI coding agent runs before it acts: packages before install, repositories after clone, code before it ships. Agent Skill, Claude Code plugin, MCP server, CLI and GitHub Action. Zero dependencies.  
Language: JavaScript · licence: MIT · topics: agent-skills, claude, cli, gemini-cli-extension, github-actions, malware-detection, mcp, npm-security, pypi, sast, secret-scanning, security, supply-chain-security · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
vetcode

The security check your AI coding agent runs before it acts.
Before it installs a package, after it clones a repository, before your code ships.
Zero dependencies. Reads, never runs. Works without an agent too.

```bash
# Claude Code: the skill plus the guard that checks installs and clones
claude plugin marketplace add openyard-cloud/vetcode && claude plugin install vetcode@openyard

npx skills add openyard-cloud/vetcode # any other agent, as a skill
npx github:openyard-cloud/vetcode#v0.8.21 . # no agent: scan a project, a package or a cloned repo
```

An agent installs a package in a second and runs a cloned project without reading it. vetcode is the check in between. It is three things:

| | What it does | Where it runs |
|---|---|---|
| **The guard** | Answers allow, ask or deny before a package is installed or an MCP server is added, and reads a repository right after it is cloned | Claude Code, Codex CLI and Gemini CLI, on their own; other agents call it as a tool |
| **The scanner** | Reads a folder for malware, supply-chain attacks, attacks on agents, leaked secrets, and server and CI problems, and lists the places in web code worth reading | Skill, MCP server, command line, GitHub Action |
| **The review procedure** | Tells your agent how to confirm each finding by reading the code, and what to report | Skill, MCP server |

Nothing from the code it looks at is installed, built or run. It needs Node.js 18 or newer and nothing else. Free and open source (MIT),
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.5599578022956848}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 116. [ki10 · known_item] stdlib numerical library for javascript

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly stdlib-js/stdlib. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**RightCapitalHQ/frontend-libraries** — The RightCapital Frontend Libraries are projects that focus on providing reusable helper functions, making life easier.  
Language: TypeScript · licence: MIT · topics: frontend, helpers, tools, typescript, typescript-library · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Introduction
This is a Mono repository contains a set of useful libraries/helpers in TypeScript.

it including the following packages:

- @rightcapital/assert: Type-safe assertion utilities for defensive programming (API Reference)
- @rightcapital/date-helpers: A utility class providing various date formatting and parsing methods in TypeScript (API Reference)
- @rightcapital/color-helpers: Color science related helpers (API Reference)

## Development
See error handling conventions for guidance on assertions and error types.

If you are confused about Develop and _README.md_, please see the document
How to Develop (to be done)

## Adding new changes
1. After you have finished your changes, run `git add` with the files you have changed.
2. Run `pnpm run commit` to create a commit that follows the Conventional Commits specification (enforced via commitlint).

## Releasing changes
1. Ensure there are no uncommitted changes in your working directory.
2. Run `pnpm run change` to create a version plan describing the change type and affected packages.
3. Push your branch and open a PR to `main`.
4. After the PR is merged, a Release PR is automatically created. Merging the Release PR triggers package publishing to npm.

## Bootstrap
Install all dependencies:

```sh
pnpm install
```

## Common commands
```sh
pnpm run build # Build all packages
pnpm run test # Run all tests
pnpm run lint # Run ESLint + Prettier checks
pnpm run fix # Auto-fix linting issues
pnpm run typecheck # TypeSc
```

</details>

audit: sources {"lexical": {"rank": 25, "score": 0.3365320563316345}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 117. [ty10 · typo] rust web framwork

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Same as te07: Highly relevant: web frameworks written in Rust; Relevant: Rust HTTP servers/routers; Marginal: Rust web apps.

**rust-off-rails/rustoffrails** — The opinionated web stack for the AI era: Rails' conventions, without Rails. Markdown conventions, a tested app template and checks that tell coding agents how to build a full-stack Rust web app.  
Language: Rust · licence: Apache-2.0 · topics: ai-agents, axum, claude-code, framework, htmx, phoenix, rails, rust, seaorm, web-framework · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Rust off Rails
> The opinionated web stack for the AI era.

**Rust off Rails** is a web framework for AI coding agents. It ships no library you depend on: it's a set of Markdown files that tell agents how to build a full-stack Rust web app (one blessed stack, one directory layout, one way to do each thing), plus the **app template** those files describe, as real, tested files the agent copies instead of retyping (template/).

The convention lives in the prose; the code is copied from the template and its parts, then written by the agent for everything app-specific. Humans still write none of it.

## Install (one line)
```sh
curl -fsSL https://rustoffrails.org/install.sh | sh
```

It checks for Rust (and offers rustup), installs the cargo tools the framework uses as prebuilt binaries, downloads and **SHA-256-verifies** the framework into `~/.offrails/`, installs the Claude Code plugin if `claude` is on your PATH, and adds an `offrails` command. No sudo, no telemetry, and it's safe to re-run. Add `--dry-run` to see the plan first. INSTALL.md explains every step, with a manual equivalent.

```sh
offrails new bookshelf "people track the books they've read" # starts Claude Code (or Codex) with /offrails:new
offrails doctor # prerequisites and versions
offrails update # latest release
```

## Field tests: real apps, ported by agents
We test the framework by having agents port well-loved open-source apps to it. Each port puts the docs, the template and the parts up against a prod
```

</details>

audit: sources {"lexical": {"rank": 9, "score": 0.4081597626209259}, "semantic": {"rank": 14, "score": 0.7289921802883157}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 118. [nl09 · nl_discovery] sanitize HAR files and logs to remove tokens and personal data

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: redacts secrets/PII from HAR or log files. Relevant: general log/PII redaction tools. Marginal: secret scanners that only detect.

**sunasty-labs/har-sanitizer** — Zero-dependency HAR 1.2 whitelist sanitizer, privacy inspector, waterfall analyzer, and cURL generator with CLI  
Language: JavaScript · licence: MIT · topics: cli, curl, har, har-sanitizer, http-archive, javascript, privacy, redaction, security, zero-dependencies · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## har-clean (`@sunasty/har-sanitizer`)
Zero-dependency TypeScript/ESM library and CLI (`npx har-clean`) for **HAR 1.2** whitelist privacy sanitization, forensic secret inventory, bounded JSON parsing, waterfall timing analysis, and cURL extraction.

- **Documentation**: har-sanitizer Reference
- **Live Browser Demo**: sunasty.com/har-sanitizer/ (runs locally without uploads)
- **Agent Skill (`agentskills.io`)**: `npx skills add sunasty-labs/skills --skill har-clean`

## Installation
```bash
# npm (Node.js / bundlers)
npm install har-clean

# JSR (@sunasty/har-sanitizer for Deno / Bun / Node)
npx jsr add @sunasty/har-sanitizer
deno add jsr:@sunasty/har-sanitizer
```

## Programmatic Usage
```ts
import { inspectHar, buildSafeDefaultPolicy, sanitizeHar } from 'har-clean'; // or '@sunasty/har-sanitizer' on JSR

const inspection = inspectHar(harJsonString);
console.log(inspection.domains, inspection.totalLocations);

const policy = buildSafeDefaultPolicy(harJsonString, {
 retainPaths: false,
 retainTimes: false,
});

const result = sanitizeHar(harJsonString, policy);
console.log(result.har);
console.log(result.report.removals.length);
```

## CLI Usage
```bash
npx har-clean trace.har -o clean.har
npx har-clean trace.har --retain-paths --domains api.example.com --report audit.json -o clean.har
npx har-clean trace.har --inspect
har-clean - < raw.har > clean.har
```

## Exported API
| Export | Description |
| :--- | :--- |
| `parseHarDocument(text)` | Enforces exact JSON parsing (`J
```

</details>

audit: sources {"lexical": {"rank": 11, "score": 0.6036220788955688}, "semantic": {"rank": 2, "score": 0.7461412913498159}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 119. [te07 · tech_discovery] web framework in Rust

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: HTTP/web frameworks written in Rust. Relevant: Rust HTTP servers/routers. Marginal: web apps built with Rust.

**wyziedevs/wisp** — A fast, fun web framework for Rust.  
Language: Rust · licence: MIT · topics: blazingly-fast, framework, full-stack, reactive, rust, webdevelopment · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
Wisp

A fast, fun web framework for Rust.

 Docs ·
 Quick Start ·
 Tutorial ·
 Benchmarks ·
 Blog ·
 Discord

File routes, `.wisp` templates compiled to Rust, form actions that work without JavaScript, and one binary to deploy. A folder is a URL, and its `+page.wisp` is the page: a short block of Rust that loads data and handles forms, then markup. The whole app, styles and static files included, becomes one small binary.

## Why Wisp
- **Fast.** A route pays only for the features it uses, and a change that touches the request path is checked by an instructions-per-request A/B before it lands.
- **Cheap to write.** The small test app takes 476 tokens in Wisp against 1,043 in Nuxt, 2.2x to 3.9x across the stacks measured. See Tokens for the method and the apps measured.
- **Durable.** Fast paths are proven at startup and fall back, and a panic in a handler is caught and answered as a 500. There is no unsafe code outside the Linux I/O drivers and the edge exports.
- **Flexible.** Forms, JSON APIs, uploads, signed cookies, hooks and components. Wisp gives you tools, not an auth or database layer.

## Quick Start
You need Rust 1.88 or later.

```sh
cargo install wisp-web
wisp new my-app
cd my-app
wisp dev
```

Then open http://127.0.0.1:3000. The Quick Start walks through the first page, and the Tutorial builds a small app with a form and a table.

## Contributing
Issues and pull requests are welcome. Read CONTRIBUTING.md and the design rules in CLAUDE.md first: speed, then token
```

</details>

audit: sources {"semantic": {"rank": 1, "score": 0.7675186389011835}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 120. [am04 · ambiguous] lightweight server

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: small HTTP/web servers, lightweight application servers or game servers, minimal home servers. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**livekit/server-sdk-go** — Go Realtime SDK and server API for LiveKit  
Language: Go · licence: Apache-2.0 · topics: go, livekit · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## LiveKit Go SDK
Use this SDK to interact with LiveKit server APIs and create access tokens from your Go backend.

[!NOTE]

Version 2 of the SDK contains a small set of breaking changes. Read the migration guide for a detailed overview of what has changed.

## Installation
```shell
go get github.com/livekit/server-sdk-go/v2
```

Note: since v1.0 release, this package requires Go 1.18+ in order to build.

## Token creation
```go
import (
 "time"

 lksdk "github.com/livekit/server-sdk-go/v2"
 "github.com/livekit/protocol/auth"
)

func getJoinToken(apiKey, apiSecret, room, identity string) (string, error) {
 at := auth.NewAccessToken(apiKey, apiSecret)
 grant := &auth.VideoGrant{
 RoomJoin: true,
 Room: room,
 }
 at.SetVideoGrant(grant).
 SetIdentity(identity).
 SetValidFor(time.Hour)

 return at.ToJWT()
}
```

## Authentication
Every request to the server APIs is authenticated. `LiveKitAPI` (and each service client) supports two modes:

- **API key & secret** — recommended for backend use. The SDK signs a short-lived token per request from your key and secret. Keep your API secret on the server; never ship it to a client.
- **Access token** — for frontend / client-side use, where the API secret must not be exposed. Pass a pre-signed access token that already carries the grants for the operations you'll perform; the SDK sends it verbatim. Mint it on your backend and hand it to the client.

```go
// Backend (API key & secret): set LIVEKIT_URL, LIVEKIT_API_KEY, and
// LIVEKIT_API
```

</details>

audit: sources {"fuzzy_name": {"rank": 2, "score": 0.3103448152542114}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 121. [ty10 · typo] rust web framwork

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Same as te07: Highly relevant: web frameworks written in Rust; Relevant: Rust HTTP servers/routers; Marginal: Rust web apps.

**yawn-rs/yawn** — A full-stack web framework for Rust.  
Language: Rust · licence: Apache-2.0 · topics: frontend, fullstack, reactive, rsx, rust, signals, ssr, wasm, web-framework, webassembly · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
A full-stack web framework for Rust: .rsx components, fine-grained reactivity, server-side rendering.

 Examples ·
 .rsx guide ·
 Router ·
 Reactivity ·
 Editors ·
 Benchmarks

```rust
// src/counter.rsx
component Counter() {
 let count = signal(0i32);
 let double = memo(move || count.get() * 2);

 view {
 <button on:click={move || count.update(|c| *c += 1)}>"Clicked {count} times"</button>
 <p>"double = {double}"</p>
 if count.get() >= 10 { <p>"that's a lot"</p> }
 }
}
```

Components are written in `.rsx`: ordinary Rust next to declarative markup. The build step turns
them into plain Rust files you can read.

> **Early stage.** The core works, but APIs will change and a few pieces are still missing (see
> Status).

## Quick start
You need Rust with the `wasm32-unknown-unknown` target. `yawn` uses the `wasm-bindgen` CLI on your
`PATH` when it matches the project, and otherwise downloads the matching release once into a cache.

```sh
rustup target add wasm32-unknown-unknown
cargo binstall yawn-cli # the `yawn` command; `cargo install yawn-cli` compiles it instead

yawn new my-app --tailwind
cd my-app
yawn dev # http://127.0.0.1:3000
```

| command | does |
|---|---|
| `yawn dev` | builds the client and the server, serves, watches, reloads (`--port` picks the port) |
| `yawn build` | production build into `dist/`; run the binary from there (`--static` writes HTML for a static host into `dist/public`) |
| `yawn new <dir>` | creates a project (`--tailwind` turns Tailwind on); `y
```

</details>

audit: sources {"semantic": {"rank": 2, "score": 0.7491596640158154}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 122. [nl19 · nl_discovery] provision cloud infrastructure from code

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: infrastructure-as-code frameworks/tools. Relevant: IaC modules/providers. Marginal: deployment scripts for one service.

**go-to-cloud/go-to-cloud** — 简称"GTC"，是一款非常适合小型团队快速将代码通过构建后发布到K8S的部署工具。不需要学习专业的k8s、容器镜像知识也能轻松上手搭建一套自己的CI/CD服务平台。  
Language: Go · licence: Apache-2.0 · topics: cicd, cloud, devops, docker, golang, k8s, kubernetes, pipeline · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Install 安装
使用文档

## Develop 开发环境

## 官网 | 在线体验
> 体验账号：gotocloud / gtcgct123!

**Go-To-Cloud**，简称`GTC`，是一款快速将代码构建并发布到K8S的上云工具。不需要学习专业的k8s、容器镜像知识也能轻松上手使用，工具的部署也做到了极简，抛开了大多数CI/CD工具对第三方工具(`jenkins`、`ArgoCD`等)的依赖，仅需MySQL、镜像仓库，并指定用于构建和部署的K8S机器，即可搭建一套自己的CI/CD服务平台。

> Go-To-Cloud正在奔跑中成长，非常渴望倾听你们的**声音**

## Features 功能
- 项目管理
 - 创建项目，并配置项目的代码分支、构建及部署环境
 - 构建项目：将项目打包为镜像放到镜像仓库并打上tag
 - 部署项目：配置项目运行的环境、端口、健康检查等参数，并将项目镜像`发布`或`回滚`到目标k8s环境
 - 监控项目：查看在k8s中运行的项目实例，并可`伸缩`、`重启`实例，以及查看`容器日志`和进入容器内部执行`Shell`命令
- 配置管理
 - 代码仓库：用于创建项目的时候指定代码及分支，以及构建过程中拉取代码
 - 构建节点：用于执行构建和打包镜像指令的k8s环境
 - 制品仓库：构建的镜像存放的仓库，管理构建的结果、复制镜像地址，查看历史构建记录
 - 部署环境：项目最终运行的k8s环境
- 应用监控：伸缩、重启及管理应用
- 账号管理：
 - 创建用户：系统的使用者
 - 创建组织：项目是由`组织`维护，同一`组织`里的用户可以查看及管理归属的`项目`
 - 权限管理：项目权限是基于`RBAC`模型管理，查看介绍

## 运行环境
- 制品仓库

 如果没有，可以利用`docker`在本地搭建一个
```shell
# 本地搭建registry:v2
docker run -d -p 5000:5000 --restart always --name registry registry:2
```

注意需要在docker中配置允许非加密地址
```yaml
"insecure-registries": [
 "127.0.0.1:5000",
 .... 其他地址
]
```

- 代码仓库

 目前支持 `gitlab` `gitea` `github`

- 构建节点
 k8s

- 部署环境(非必需)

 如果仅构建镜像，则不需要配置`部署环境`，部署环境目前仅支持k8s，试用时可以与构建节点用同一个k8s集群

## 准备工作
1. 创建数据库
```sql
create database gotocloud character set utf8mb4;
```

2. 修改配置
> 配置位于: con/appsettings.yaml

```yaml
db: # 数据库配置
 user: # 数据库用户名
 password: # 数据库密码
 host: # 数据库地址
 schema: gotocloud # 数据库名，默认不用修改
jwt: # jwt配置，建议修改security，其他可以保持不变
 security: thisisunsafeuntilyouchangit
 realm: GOTOCLOUD
 idkey: id
builder: # 打包镜像的服务，一般不用修改
 kaniko: go-to-cloud-docker.pkg.coding.net
```

</details>

audit: sources {"lexical": {"rank": 20, "score": 0.41863009333610535}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 123. [am04 · ambiguous] lightweight server

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: small HTTP/web servers, lightweight application servers or game servers, minimal home servers. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**openember/emberlite** — EmberLite: A lightweight application framework tailored for Embedded Linux, optimizing resources with a minimal core for efficient development.  
Language: C · licence: Apache-2.0 · topics: c, embedded-systems, framework, linux, middleware, robot, runtime · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## EmberLite
EmberLite 是一个专为嵌入式 Linux 打造的轻量级应用框架，它拥有精简的架构设计，让你可以聚焦核心业务，为你的智能设备快速构建高性能应用。

## 概述
EmberLite 是一个纯 C 语言实现轻量级嵌入式软件框架，支持多节点设计，节点间通过“发布-订阅”方式进行消息传递，这有点类似于 ROS2。但我们的目标不是为了替代 ROS2，而是希望在轻量的智能设备中，加快嵌入式 Linux 软件的开发。

在嵌入式领域，C++ 和 Python 虽然功能强大，但往往伴随着运行时开销（Runtime Overhead）、复杂的依赖链和不可预测的内存占用。例如，在工业控制或航空航天领域，C++ 的动态内存分配和虚函数表查找有时被视为“不可控因素”。纯 C 的静态内存管理和直接函数调用能提供更高的确定性，更容易通过 MISRA C 等安全标准认证。这是我们在 OpenEmber 项目之外再打造一个纯 C 的 EmberLite 项目的原因。

## 应用场景
- 机器人
- 工业设备
- 医疗设备
- 仪器
- 边缘计算设备
- IoT 网关
- 3D打印机
- 无人机
- 智能咖啡机
```

</details>

audit: sources {"semantic": {"rank": 2, "score": 0.7083338362476014}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 124. [me03 · metadata] Python data validation library under a permissive license

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: data/schema validation libraries. Relevant: data quality or parsing libraries with validation. Marginal: form validation in web frameworks. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**explosion/srsly** — 🦉 Modern high-performance serialization utilities for Python (JSON, MessagePack, Pickle)  
Language: Python · licence: MIT · topics: json, msgpack, pickle, python, python-2, python-3, serialization, ujson, yaml · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## srsly: Modern high-performance serialization utilities for Python
This package bundles some of the best Python serialization libraries into one
convenience package, with a high-level API that makes it easy to write code
that's correct across platforms and Pythons. This allows us to provide all the
serialization utilities we need in a single binary wheel. Currently supports
**JSON**, **JSONL**, **MessagePack**, **Pickle** and **YAML**.

## Motivation
Serialization is hard, especially across Python versions and multiple platforms.
After dealing with many subtle bugs over the years (encodings, locales, large
files) our libraries like spaCy and
Prodigy had steadily grown a number of utility functions to
wrap the multiple serialization formats we need to support (especially `json`,
`msgpack` and `pickle`). These wrapping functions ended up duplicated across our
codebases, so we wanted to put them in one place.

`srsly` currently includes wrappers around the following packages:

- `ujson`
- `msgpack`
- `cloudpickle`
- `ruamel.yaml` (without unsafe
 implementations!)

Additionally, it includes a heavily customized fork of
`msgpack-numpy`, with corrected
round-trip behaviour for np.float64 objects.

## Installation
`srsly` can be installed from pip.

```bash
python -m pip install srsly
```

Or from conda via conda-forge:

```bash
conda install -c conda-forge srsly
```

This will automatically install/upgrade all dependencies.

numpy and cupy are optional dependencies for msgpack.

```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.6268916130065918}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 125. [co08 · contribution] how to build from source and run the tests for a C++ graphics plugin

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**toyota-connected/ihs_carla_bridge** — Bridges the ivi-homescreen headless-vulkan backend to CARLA (Unreal Engine 5): shares the Flutter UI as zero-copy Vulkan images over a Unix socket and returns input. dart:ffi plugin.  
Language: C++ · licence: Apache-2.0 · topics: automotive, carla, carla-simulator, dart-ffi, dma-buf, embedded-linux, flutter, flutter-embedder, ivi, ivi-homescreen, unreal-engine, unreal-engine-5, vulkan, zero-copy · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## ihs_carla_bridge
A dart:ffi plugin that bridges an **ivi-homescreen** `headless-vulkan` backend to a
**CARLA** (Unreal Engine 5, Vulkan RHI) process: it hands CARLA the Flutter UI as a
zero-copy Vulkan image pool over a Unix socket and pumps pointer input back. The
Flutter app opts into CARLA by loading this module; the shell stays free of any
simulator knowledge.

The shell renders and exports; **this module transports.** It resolves the shell's
in-process export ABI (`ihs_vk_export_get_api`) via `dlsym`, marshals the pool's
memory + semaphore file descriptors out to the consumer with `SCM_RIGHTS`, and
relays presentation and input over the `ihs-vk-export` wire protocol.

## Build
```
cmake -S . -B build && cmake --build build
ctest --test-dir build --output-on-failure
```

Requires a C++23 compiler. Apache-2.0 licensed.

The Unreal plugin is not part of the CMake build. Link it into a CARLA
(Unreal Engine 5) checkout and build CARLA as usual:

```
ln -s "$PWD/unreal/IhsVkExport" <carla>/Unreal/CarlaUnreal/Plugins/IhsVkExport
```

Only the plugin's own source is kept here. It contains no Unreal Engine code,
and its build output (`Binaries/`, `Intermediate/`) is not committed.

## Layout
```
include/ihs_carla_bridge/
 wire_protocol.h ihs-vk-export protocol v1 — the bridge <-> CARLA contract
 (message framing + payloads; fds ride SCM_RIGHTS)
 vk_export.h the shell's in-process C ABI this module consumes
 (ihs_vk_export_get_api function table + pool descriptors)
 bridge_c_ap
```

</details>

audit: sources {"semantic": {"rank": 1, "score": 0.6912342765890024}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 126. [me03 · metadata] Python data validation library under a permissive license

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: data/schema validation libraries. Relevant: data quality or parsing libraries with validation. Marginal: form validation in web frameworks. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**germanicdev/germanic** — Schema-validated binary data for AI agents. JSON → .grm compiler with zero-copy FlatBuffers.  
Language: Rust · licence: Apache-2.0 · topics: ai-agents, binary-format, cli, flatbuffers, mcp, open-source, rust, schema, validation, zero-copy · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## GERMANIC
*"Germans have a word for everything."* Yeah. And now they have a binary format too. Because of course they do.

What happens when a construction engineer from Vienna gets bored over Christmas, discovers Rust, and starts asking questions that won't go away? You get a strict, schema-validated binary format with a name that's exactly as subtle as you'd expect.

> Know the Simpsons bit? Germans Who Say Nice Things. GERMANIC doesn't say nice things. GERMANIC says: *"Phone number missing. Won't compile."*

---

**Everywhere AI touches data, a contract is missing. GERMANIC is that contract.**

`cargo install germanic`

---

## Quick Start
```bash
cargo install germanic

# 1. Start with any JSON
echo '{"name": "Dr. Sonnenschein", "phone": "+49 30 1234567"}' > practice.json

# 2. Generate a schema
germanic init --from practice.json --schema-id health.practice.v1

# 3. Compile to validated binary
germanic compile --schema practice.schema.json --input practice.json --output practice.grm

# 4. Inspect the result
germanic inspect practice.grm
```

JSON in. Validated binary out. No Rust knowledge required. No FlatBuffer knowledge required.

---

## Contributing
Contribute schemas, report bugs, discuss ideas — all welcome. Schema definitions are JSON, no Rust required. And if you do write Rust: the compiler is happy about pull requests.

If you have a domain that's missing — a flower shop, a coworking space, a dog groomer — open an issue or submit a PR. The schema format is sim
```

</details>

audit: sources {"constraint_negative": {"rank": null, "score": null}}; constraint violations None

Your grade (0-3): ____   notes: ____

## 127. [am01 · ambiguous] go

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: the Go programming language (libraries/tools/learning resources), the board game Go. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**IncepTools/go** — An opinionated application framework for Go services: modules, dependency injection, secure HTTP, scoped data, lifecycle, scheduling, queues, events, and reliability.  
Language: Go · licence: Apache-2.0 · topics: architecture, cli, dependency-injection, fiber, framework, go, golang, gorm, microservices, modular-architecture, observability, opentelemetry, web-framework · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## inceptools
**An opinionated application framework for Go services.**

Modules, dependency injection, guards, interceptors, typed errors, structured
observability, a scoped data layer, scheduling, caching, locks, idempotency, an outbox — and a CLI that
scaffolds all of it, migrates your database, and then checks you kept to it.

Documentation · First steps · Serverless · Examples · Roadmap

## Why
Go gives you a standard library and gets out of the way. That is the right
default for a program and the wrong one for the twentieth service in an
organisation, because by then every team has answered the same questions
differently: where business logic lives, what an error looks like on the wire,
who applies the ownership filter on a query, whether a scheduled job runs on
one replica or all of them.

inceptools answers them once. Interfaces and functions, not annotations and
reflection; nothing resolved by magic at runtime; nothing that fails at 2am
that could have failed at boot.

| | |
|---|---|
| **An ownership filter you cannot forget** | A scoped repository applies it and *refuses* a query with no account on the context. Remembering `.Where("account_id = ?")` in every query fails silently — by returning another customer's rows. |
| **One response shape, one leak check** | Every reply goes through one funnel, so "did a driver error just reach a client" is checked once rather than at four hundred call sites. |
| **Routes as data** | A controller returns its routes. The same va
```

</details>

audit: sources {"lexical": {"rank": 9, "score": 0.45218104124069214}, "exact_name": {"rank": 2, "score": 0.5}, "fuzzy_name": {"rank": 2, "score": 1.0}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 128. [am04 · ambiguous] lightweight server

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: small HTTP/web servers, lightweight application servers or game servers, minimal home servers. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**mcp2cli/source-code** — MCP-ecosystem CLI adapter — convert MCP servers into discoverable, scriptable CLI tools.  
Language: Rust · licence: Apache-2.0 · topics: agent, ai, cli, mcp, mcp-server, mcp2cli, model-context-protocol, terminal · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## mcp2cli
**Turn any MCP server into a native command-line application.**

Server tools become verbs. Resources become nouns. Prompts become workflows. No MCP protocol knowledge required at the terminal.

```bash
# One binary. Any server. Real CLI commands.
email ls
email send --to user@example.com --subject "Hi" --body "Meeting at 3"
email get mail://inbox
staging deploy --version 2.1.0 --background
prod --json doctor | jq '.data.server'
```

---

## Why mcp2cli?
MCP (Model Context Protocol) defines a powerful standard for servers to expose tools, resources, and prompts. But interacting with an MCP server requires JSON-RPC plumbing, session negotiation, and protocol-level knowledge — none of which belongs in a CLI.

mcp2cli bridges that gap:

| Problem | mcp2cli |
|---------|---------|
| MCP requires JSON-RPC plumbing | Auto-discovers capabilities → typed `--flags` from JSON Schema |
| Testing MCP servers needs custom client code | Point, shoot: `mcp2cli --url http://localhost:3001/mcp ls` |
| Each server needs its own CLI wrapper | One binary + config files = unlimited server bindings |
| AI agents can't easily call MCP tools from shell | `--json` output → structured envelopes for programmatic parsing |
| CI/CD can't orchestrate MCP operations | Exit codes, JSON output, pipes, `--timeout`, `--background` |
| Server tools have cryptic protocol names | Profile overlays rename, group, and hide commands |

---

## What is collected
- Command category (e.g. "tool_invoke", "disc
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.4677581489086151}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 129. [nl19 · nl_discovery] provision cloud infrastructure from code

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: infrastructure-as-code frameworks/tools. Relevant: IaC modules/providers. Marginal: deployment scripts for one service.

**lentago/kalmia** — Kalmia — the Lentago Labs provisioning system for workstations, VMs, and containers. Terraform owns the Proxmox guest layer — every VM and LXC on the cluster, applied on merge via a LAN self-hosted runner — with a template forge building the LXC images; Ansible roles provision the machines across four workstation profiles.  
Language: Jinja · licence: MIT · topics: ansible, claude, devops, infrastructure-as-code, lentago, provisioning, workstation · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## kalmia
**Kalmia** is the Lentago Labs provisioning system for workstations, VMs, and
containers. It has three layers, split by what they own:

- **Ansible** (repo root) — what's *inside* a machine's OS: idempotent,
 role-based workstation provisioning that turns a fresh Linux box into a
 configured dev workstation across five targets.
- **Terraform** (`terraform/`) — which Proxmox guests *exist* on
 the on-prem Proxmox cluster, the machines in our own building. Terraform owns
 **every VM and LXC on the cluster** (bar one released to
 claytonia), applied on merge from a LAN
 self-hosted runner.
- **Forge** (`forge/`) — the versioned machine *images* those guests
 are cut from.

```mermaid
graph TB
 subgraph github ["GitHub Actions (cloud)"]
 PR("pull request")
 PUSH("push to main")
 VALIDATE["validate / ubuntu-latest\nfmt · init · validate"]
 end

 subgraph aws ["AWS S3 (cloud)"]
 STATE[("state backend + lock table")]
 end

 subgraph runner ["LAN self-hosted runner (LXC 115)"]
 PLAN["plan — posts diff as PR comment"]
 APPLY["apply — serialised, no cancel-in-progress"]
 end

 subgraph pve ["homelab-cluster (Proxmox)"]
 GUESTS["every VM + LXC\nexcept claytonia's runner pool"]
 end

 FORGE["forge/ — substrate.sh\nbuilds versioned LXC templates"]
 ANSIBLE["Ansible — separate plane\nsite.yml / pub.yml / brasenia.yml / pe-publish.yml / pm-publish.yml / minecraft-runner.yml / minecraft-lan.yml\nidempotent roles provision inside each guest"]

 PR --> VALIDATE
 VALIDATE -->|"same-re
```

</details>

audit: sources {"semantic": {"rank": 8, "score": 0.7239296436310637}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 130. [te07 · tech_discovery] web framework in Rust

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: HTTP/web frameworks written in Rust. Relevant: Rust HTTP servers/routers. Marginal: web apps built with Rust.

**totoval/framework** — An out-of-the-box artisan API web-framework written in go.  
Language: Go · licence: MIT · topics: api, command-line, gin, go, job-dispatcher, laravel, nsq, rbac, redis, scheduler, totoval, web-framework · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## About Totoval
> Note: This repository contains the core code of the Totoval framework. If you want to build an application using Totoval, visit the main Totoval repository.

Totoval is an API web framework that helps Golang engineers build a performance-boiled project quickly, easily, and securely. It is more like a scaffolding, respecting Golang's programming philosophy, supported by a number of highly acclaimed, high-performance core components, as well as many easy-to-use components to quickly adapt to more business scenarios. We also believe that development must be an enjoyable and creative experience. Totoval frees developers from the painful coding process. Do less, think more.

## Roadmap
- [x] Env Configuration
- [x] Groupable Router
- [x] Request Middleware
- [x] Request Validator
- [x] Database Migration
- [x] Model Validator
- [x] Model Helper - such as `Pagination`
- [x] BigInt,BigFloat Support
- [x] Orm: Mysql
- [x] User Token JWT Support
- [x] Random Code Generate and Verification
- [x] Random String Helper
- [x] Locale Middleware
- [x] Gin Validator Upgrade to v9
- [x] Password Encryption
- [x] Validation Error Multi-Language Support
- [x] Request Logger Middleware
- [x] Infinity User Affiliation System
- [x] User Email Validation via Notification
- [x] Views Support
- [x] Language Package
- [x] Cache: Memory
- [x] Cache: Redis
- [x] Queue, Worker `nsq`
- [x] Event, Listener
- [x] Custom Artisan Command Line
- [x] Task Scheduling
- [x] Logo
- [x] Http Reque
```

</details>

audit: sources {"lexical": {"rank": 19, "score": 0.3915294110774994}, "fuzzy_name": {"rank": 1, "score": 0.4545454680919647}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 131. [te17 · tech_discovery] WebAssembly runtime

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: Wasm runtimes/VMs. Relevant: Wasm toolchains or embedding SDKs. Marginal: apps compiled to Wasm.

**marcnuri-demo/wasm-wasi-playground** — Experiments with wasm+wasi  
Language: Java · licence: Apache-2.0 · topics: java, kubernetes, wasi, wasm, webassembly · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## KWasmer
KWasmer provides a set of tools to help you run WebAssembly Containers on Kubernetes.
See the specific README.md for more details.

## Java
See the specific README.md for more details about the container image and how it's built.

## JavaScript
See the specific README.md for more details about the container image and how it's built.

## Podman
Podman supports running wasi/wasm OCI container images through crun.

Requirements:
- crun
- crun-wasm

```bash
# Run the JavaScript image
podman run -it --rm --platform=wasi/wasm docker.io/marcnuri/hello-world-of-wasm:js
# Run the Java image
podman run -it --rm --platform=wasi/wasm docker.io/marcnuri/hello-world-of-wasm:java
```
```

</details>

audit: sources {"semantic": {"rank": 2, "score": 0.7180946301278366}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 132. [me03 · metadata] Python data validation library under a permissive license

*Intent:* Discovery with explicit filters (as set in the UI).  
*Criteria:* Highly relevant: data/schema validation libraries. Relevant: data quality or parsing libraries with validation. Marginal: form validation in web frameworks. Topical relevance is judged on the text; the hard constraints are checked separately and deterministically.

**SmartFactory-KL/appysetty** — Simplistic application configuration based on a dataclass  
Language: Python · licence: MIT · topics: application-configuration, config, configuration, configuration-management, python, yaml · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## ApPySetty ⚙️
**A simple, type-safe Python library for managing application configuration from Environment variables and YAML.**

ApPySetty uses Python dataclasses as the single definition of your application configuration. It can load values from configuration files and environment variables and generate documentation from the same definition.

## Quick Start
Install:

```bash
uv add appysetty
```

Define your configuration and read from Environment:

```python
from dataclasses import dataclass

from appysetty import EnvSource, read_configuration

@dataclass
class Config:
 host: str = "localhost"
 port: int = 8080
 debug: bool = False

config = read_configuration(
 Config,
 EnvSource(),
)
```

Or load values from YAML:

```yaml
host: localhost
port: 8080
debug: false
```

```python
config = read_configuration(
 Config,
 YamlSource(path="yaml_file.yaml"),
)
```

Or both:

```python
config = read_configuration(
 Config,
 [YamlSource(path="yaml_file.yaml"), EnvSource()],
)
```

> [!note]
> Sources are applied in order. Later sources override values from earlier sources.

And also document your configuration with an example .yaml and a markdown document:

```python
write_configuration_documentation(Config, output_dir=Path("./docs"))
```

## Development
Clone the repository and install the development dependencies:

```bash
git clone https://github.com/SmartFactory-KL/appysetty.git
cd appysetty
uv sync
```

Run the tests:

```bash
uv run pytest
```

Run tests with coverage:

``
```

</details>

audit: sources {"semantic": {"rank": 23, "score": 0.6538579486862525}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 133. [ki10 · known_item] stdlib numerical library for javascript

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly stdlib-js/stdlib. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**Explore-In-HMOS/library-portable-debug-panel** — ArkTS debug library for HarmonyOS apps that captures console and hilog output natively, shows it in a floating overlay and saves it as JSONL.  
Language: C++ · licence: MIT · topics: arkts, debugging, developer-tools, harmonyos, hilog, library, logging, ohpm, wearable · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
> **Note:** To access all shared projects, get information about environment setup, and view other guides, please visit Explore-In-HMOS Index.

## Portable Debug Panel
On-device log panel for HarmonyOS apps. Captures console and hilog output natively,
displays it in a floating overlay you can open from any screen, and stores it as JSONL for later analysis.
It requires no changes to your code. Every log line your app already writes is picked up as it is, including output from libraries running in the same process.

## Installation
```bash
ohpm install @explore-in-hmos/portable_debug_panel
```

## Debug Panel Usage
```ets
import { DebugKit } from '@explore-in-hmos/portable_debug_panel';

export default class EntryAbility extends UIAbility {
 onCreate(want: Want, launchParam: AbilityConstant.LaunchParam): void {
 DebugKit.init(this.context, 1);
 }

 onWindowStageCreate(windowStage: window.WindowStage): void {
 windowStage.loadContent('pages/Index', (err) => {
 if (err.code) {
 return;
 }
 DebugKit.attach(windowStage);
 });
 }

 onWindowStageDestroy(): void {
 DebugKit.detach();
 }
}
```

That is the whole integration. init starts log capture and needs no UI, so calling it early means startup logs are captured too. attach mounts the button onto the window.

The second argument of init controls file output. 0 writes nothing, 1 stores the timestamp, level and message, 2 stores only the message. Any other value counts as 0.

Both calls are safe to repeat and the order does not matte
```

</details>

audit: sources {"lexical": {"rank": 30, "score": 0.32471126317977905}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 134. [te17 · tech_discovery] WebAssembly runtime

*Intent:* Find a repository built with or for the named technology.  
*Criteria:* Highly relevant: Wasm runtimes/VMs. Relevant: Wasm toolchains or embedding SDKs. Marginal: apps compiled to Wasm.

**Morphicai/harness-fe** — The agent that built it never leaves. A source-aware harness for every AI-built app — source-mapped build plugins, an MCP daemon, and a runtime client that let the agent keep watching, listening, and fixing the app long after it ships.  
Language: TypeScript · licence: MIT · topics: agent-runtime, ai-agents, claude-code, cursor, developer-tools, frontend, mcp, model-context-protocol, nextjs, observability, react, source-maps, vite-plugin, vue, webpack-plugin · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
本仓文档入口 · 本地工程约定

Harness-FE

 The agent that built it never leaves.

 A source-aware harness for every AI-built app — source-mapped build plugins, an MCP gateway, and a runtime client that let the agent keep watching, listening, and fixing the app long after it ships.

 Every AI-coded app should ship with the runtime that keeps it bonded to the agent that built it. — see VISION.md

---

## Getting Started
> **In a hurry?** Jump to the 90-second Quickstart.

## Prerequisites
- **Node.js** >= 20
- **pnpm** >= 8 (recommended), npm >= 9, or yarn >= 1.22

## Installation
**pnpm** (recommended):
```bash
pnpm add -D @harness-fe/vite @harness-fe/runtime
```

**npm:**
```bash
npm install -D @harness-fe/vite @harness-fe/runtime
```

**yarn:**
```bash
yarn add -D @harness-fe/vite @harness-fe/runtime
```

## Quick start — Vite + React (6 steps)
1. **Install packages**:
 ```bash
 pnpm add -D @harness-fe/vite @harness-fe/runtime
 ```

2. **Configure Vite** — add the plugin to your `vite.config.ts`:
 ```typescript
 import { defineConfig } from 'vite';
 import react from '@vitejs/plugin-react';
 import { harnessFE } from '@harness-fe/vite';
 export default defineConfig({ plugins: [react(), harnessFE()] });
 ```

3. **Install the agent skill** *(recommended — do this first)* — teach your agent how to drive harness-fe so you don't have to hand-hold it:
 ```bash
 npx @harness-fe/skill install # auto-detects Claude Code / Cursor / Kiro
 ```
 The skill drops a curated playbook (mental model + too
```

</details>

audit: sources {"lexical": {"rank": 15, "score": 0.3198539912700653}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 135. [co13 · contribution] Java library accepting first-time contributors

*Intent:* Find a project where the user can contribute; contribution readiness is part of the intent.  
*Criteria:* Topic match is required (grade 0 if off-topic). Highly relevant: on-topic and shows contribution readiness (CONTRIBUTING guide, setup/build/test instructions, issue labels for newcomers) in the evidence. Relevant: on-topic, active open project without explicit contributor docs. Marginal: on-topic but archived, a personal/demo repo, or no sign it accepts contributions.

**Covata/delta-sdk-java** — Reference SDK (Java) for Covata Delta  
Language: Java · licence: Apache-2.0 · topics: delta, delta-sdk-java, java, sdk, security, shared-secrets · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Covata Delta Java SDK
Covata Delta provides an easy to use framework for sharing secrets across networks, and organisations.

## Prerequisites
* Java 1.8+
* JCE Unlimited Strength Jurisdiction Policy
* Gradle

## Quick Start
Open a new terminal and perform the following steps.

Check out the code:
```
git clone https://github.com/Covata/delta-sdk-java.git
```

Go to the project root directory:
```
cd delta-sdk-java
```

Build the project and run the tests:
```
./gradlew clean build test
```

Run the file sharing example to register a new identity (you should get back an identifier for the newly created identity):
```
java -cp "./examples/fileshare/build/libs/*" com.covata.delta.sdk.examples.fileshare.Main -p passPhrase -k /path/to/keystore/ -r
```

Congratulations! You are now using Covata Delta. See the File Sharing Example section for more things to try.

## Downloading the Distribution
You can download the [latest release](https://github.com/Covata/delta-sdk-java/releases "Covata Delta SDK (Java)") and integrate the Delta SDK directly into your Java application.

You will also need to include the relevant dependencies into your class path. See the build.gradle for required dependencies.

## Examples
The SDK source comes with a number of examples that demonstrate how it can be used. You can use the examples to test our Covata Delta or use them as reference for building your own applications. It is recommended that you clone this repository to get the examples, as they ar
```

</details>

audit: sources {"lexical": {"rank": 15, "score": 0.4267471432685852}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 136. [nl09 · nl_discovery] sanitize HAR files and logs to remove tokens and personal data

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: redacts secrets/PII from HAR or log files. Relevant: general log/PII redaction tools. Marginal: secret scanners that only detect.

**insitro/redun** — Yet another redundant workflow engine  
Language: Python · licence: Apache-2.0 · topics: aws, bioinformatics, data-engineering, data-science, docker, etl, gcp, ml, python, workflow-engine · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
*yet another redundant workflow engine*

**redun** aims to be a more expressive and efficient workflow framework, built on top of the popular Python programming language. It takes the somewhat contrarian view that writing dataflows directly is unnecessarily restrictive, and by doing so we lose abstractions we have come to rely on in most modern high-level languages (control flow, composability, recursion, high order functions, etc). redun's key insight is that workflows can be expressed as lazy expressions, which are then evaluated by a scheduler that performs automatic parallelization, caching, and data provenance logging.

redun's key features are:

- Workflows are defined by lazy expressions that when evaluated emit dynamic directed acyclic graphs (DAGs), enabling complex data flows.
- Incremental computation that is reactive to both data changes as well as code changes.
- Workflow tasks can be executed on a variety of compute backend (threads, processes, AWS batch jobs, Spark jobs, etc).
- Data changes are detected for in-memory values as well as external data sources such as files and object stores using file hashing.
- Code changes are detected by hashing individual Python functions and comparing them against historical call graph recordings.
- Past intermediate results are cached centrally and reused across workflows.
- Past call graphs can be used as a data lineage record and can be queried for debugging and auditing.

To learn more, see our Medium and AWS HPC blog po
```

</details>

audit: sources {"lexical": {"rank": 1, "score": 0.7063535451889038}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 137. [nl19 · nl_discovery] provision cloud infrastructure from code

*Intent:* Find a repository that provides this capability.  
*Criteria:* Highly relevant: infrastructure-as-code frameworks/tools. Relevant: IaC modules/providers. Marginal: deployment scripts for one service.

**ai-infra-curriculum/ai-infra-senior-engineer-learning** — AI Infrastructure Senior Engineer Learning Track - Advanced ML infrastructure and technical leadership  
Language: Python · licence: MIT · topics: ai, ai-infrastructure, career-development, curriculum, devops, education, kubernetes, learning, learning-resources, machine-learning, mlops, senior-engineer, sre · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Senior AI Infrastructure Engineer - Learning Repository
> 🎓 Part of the free, open-source **AI Career Curriculum** ecosystem — Infrastructure · ML Engineering · AI Engineering · Governance · Startup · Workforce.

> 💜 **Sponsor this curriculum** — sponsorships keep the whole open-source AI Career Curriculum free and moving.

> A comprehensive, hands-on curriculum for advancing from AI Infrastructure Engineer to Senior AI Infrastructure Engineer level. Master distributed systems, advanced Kubernetes, multi-cloud architectures, and production ML infrastructure at scale.

## Overview
This repository contains the complete learning materials for the **Senior AI Infrastructure Engineer** level of the AI Infrastructure Career Path Curriculum. This is a production-oriented, hands-on curriculum designed to take experienced AI Infrastructure Engineers to the senior level through advanced concepts, real-world projects, and production-grade implementations.

## Curriculum Overview
The curriculum is organized into **10 modules** and **4 major projects**, totaling approximately **400-500 hours** of learning content.

## Prerequisites

## Technical Prerequisites
- **Development Machine**: 16GB+ RAM, 4+ cores, 100GB+ available storage
- **Cloud Access**: AWS, GCP, or Azure account with ability to provision resources
- **GPU Access**: Access to GPU instances (can use cloud credits or local GPUs)
- **Kubernetes Cluster**: Ability to create clusters (Minikube, kind, or cloud-managed)
- **GitH
```

</details>

audit: sources {"lexical": {"rank": 2, "score": 0.5465785264968872}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 138. [am01 · ambiguous] go

*Intent:* Ambiguous short query; any plausible interpretation counts.  
*Criteria:* Interpretations: the Go programming language (libraries/tools/learning resources), the board game Go. Grade against the most plausible interpretations listed; the rationale must name the interpretation used. Highly relevant: clearly central to one listed interpretation. Relevant: related to one. Marginal: tangential. Irrelevant: matches only the literal word.

**ydentifi/go** — Go SDK for Ydentifi: self-hosted multi-factor authentication and action authorization.  
Language: Go · licence: Apache-2.0 · topics: 2fa, air-gapped, authentication, authorization, go, golang, grpc, mfa, ml-dsa, mtls, multi-factor-authentication, post-quantum-cryptography, sdk, security, self-hosted, totp, transaction-signing, two-factor-authentication · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
Ydentifi Go Client

The Go client for the Ydentifi identity server. A relying party uses it to create anonymous users, to enroll their phones, and to ask them to approve sign-ins and actions. It speaks gRPC over mutual TLS.

```bash
go get github.com/ydentifi/go
```

Go 1.26.11 or later is required. The module path ends in `/go`; the package name is `ydentifi`.

---

## Quick start
```go
package main

import (
 "context"
 "log"
 "time"

 ydentifi "github.com/ydentifi/go"
)

func main() {
 client, err := ydentifi.New(
 ydentifi.WithServerAddr("auth.example.com:443"),
 ydentifi.WithCertFiles("/etc/ydentifi/rp.crt", "/etc/ydentifi/rp.key"),
 ydentifi.WithCAFile("/etc/ydentifi/ca.pem"),
 )
 if err != nil {
 log.Fatal(err)
 }
 defer client.Close()

 ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
 defer cancel()

 opaqueID, err := client.CreateUser(ctx)
 if err != nil {
 log.Fatal(err)
 }
 log.Println("created user:", opaqueID)
}
```

One `Client` is built with `New`, shared by all goroutines, and closed with `Close` when it is no longer needed. `New` does not connect; the first call does.

---

## Before the first call
The client calls a deployment of the Ydentifi server, which is self-hosted. The deployment's operator provides three inputs:

- **The server's address**: the host and port of its relying-party listener. The server listens on port 50051 unless its configuration sets another; a deployment behind a load balancer may publish another port, such 
```

</details>

audit: sources {"exact_name": {"rank": 3, "score": 0.5}, "fuzzy_name": {"rank": 3, "score": 1.0}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 139. [ki05 · known_item] the Jenkins role strategy plugin

*Intent:* Find this specific repository.  
*Criteria:* Highly relevant: exactly jenkinsci/role-strategy-plugin. Relevant: official forks/mirrors or the same project under another org. Marginal: closely related repositories of the same project (plugins, demos). Everything else is irrelevant.

**akamai/akamai-insights-datasource** — Grafana datasource plugin for reporting data  
Language: TypeScript · licence: Apache-2.0 · topics: — · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Akamai Insights Datasource Plugin
Use Akamai Insights Datasource Plugin for Grafana to visualize and observe reporting data.
The plugin gets data from the Reporting API v2.

## Prerequisites
Before using Akamai Insights Datasource Plugin, you need to:
* Install Grafana 7.0 or newer
* Get Akamai API credentials for the Reporting API v2.

## Install Grafana 7.0 or newer
Note that your package manager may install an older version, so follow the official documentation on installing Grafana for details of the Grafana installation process for various operation systems.

## Installing this plugin on a local Grafana

## Get Akamai API credentials
To use the Reporting API v2, you need to create an API client with authentication credentials. See how to get started.

To create your authentication credentials for the Reporting API:
* Go to Control Center
* Navigate to the **Identity & Access** page.
* Under **Users and API Clients**, click **Create API client**.

* Click **Advanced**.
* Choose **Select APIs**.
* Select **Reporting API** and **READ-WRITE** access.

* Click **Create API client**.
* Copy the credentials (client_secret, host, access_token, and client token). You’ll later enter them into your Akamai Insights Datasource Plugin configuration.

Read more about creating authentication credentials.
To learn how to apply authentication in a variety of programming languages when using Akamai APIs, refer to Authenticate with EdgeGrid.

## Linux OSs (Debian, Ubuntu, CentOS, Fedora,
```

</details>

audit: sources {"lexical": {"rank": 27, "score": 0.43180686235427856}}; constraint violations []

Your grade (0-3): ____   notes: ____

## 140. [ty10 · typo] rust web framwork

*Intent:* Same need as the correctly spelled query; the misspelling must not change relevance.  
*Criteria:* Same as te07: Highly relevant: web frameworks written in Rust; Relevant: Rust HTTP servers/routers; Marginal: Rust web apps.

**adobe/spectrum-web-components** — Spectrum Web Components  
Language: TypeScript · licence: Apache-2.0 · topics: adobe, spectrum, webcomponents · archived: False · fork: False

<details><summary>README excerpt</summary>

```text
## Spectrum Web Components
This is the monorepo for Spectrum Web Components (SWC), a library of web components implementing Adobe's Spectrum design system.

While SWC is used primarily by Adobe product teams, it is open-sourced and available for general use.

SWC is developed by a core team in Adobe Design Engineering, but we welcome contributions from inside and outside Adobe.

See CONTRIBUTOR-DOCS to learn more about the project, the repository, and how you can contribute.
```

</details>

audit: sources {"lexical": {"rank": 23, "score": 0.3745662271976471}}; constraint violations []

Your grade (0-3): ____   notes: ____
