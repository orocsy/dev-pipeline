# Cross-Tool Technology Choice Gate Design

**Date:** 2026-08-31

**Status:** Proposed for review

**Pilot:** Channel Dianxiaomi XLSX import

**Canonical owner:** the `dev-pipeline` repository root

## Decision

Add a mandatory, evidence-backed Technology Choice Gate before technical architecture is approved. The gate makes “mature library plus a narrow wrapper” the default for commodity infrastructure capabilities and requires an explicit exception before building a replacement from scratch.

The gate belongs in the canonical `dev-pipeline` source and is exposed to Claude Code and Codex through thin adapters. It must not be copied into separate, independently evolving rule sets. The Channel XLSX importer is the first pilot: compare deployable parsing systems under identical correctness and adversarial tests, then choose the parser core behind a stable ingestion interface.

This document designs the gate. It does not select or replace the production XLSX parser yet.

## Evidence Boundary

Observed in the Channel branch:

- The custom parser was introduced before the parser review document.
- The committed review compared the custom parser with ExcelJS and excluded the stale npm-registry `xlsx` release.
- The current dev-pipeline Phase 4 verifies third-party surfaces that have already been chosen, but it does not require candidate discovery or a build-versus-buy comparison.
- No matching Dianxiaomi/import trace was found in the currently indexed local Claude project sessions, and no pipeline artefacts were committed with the feature.

This evidence supports “workflow provenance is currently unverified.” It does **not** prove that the developer never ran a local workflow: local artefacts may live outside the repository, have been cleaned, or have been produced on another machine/session.

## Goals

1. Require technology discovery and comparison before implementation creates lock-in.
2. Compare complete deployable systems, not a protected custom implementation against an unprotected third-party package.
3. Keep mature general-purpose behavior in libraries, project-specific policy in wrappers, and domain behavior in adapters.
4. Make the same gate usable by Claude Code, Codex, and future orchestration tools.
5. Produce a small, reviewable decision artefact with independently reproducible evidence.
6. Re-check the decision when dependencies, constraints, or risk surfaces materially change.

## Non-Goals

- Automatically choosing a dependency from download counts or a scoring formula.
- Forcing a library when no candidate satisfies the invariants.
- Replacing security engineering with package selection.
- Encoding Channel-specific XLSX rules in the cross-tool workflow.
- Requiring workflow execution logs or generated planning files to be committed to an application repository.

## Policy: Library First, Evidence Required

Every proposed capability is classified before architecture:

| Capability class | Default ownership | Examples |
|---|---|---|
| Commodity core | Mature third-party library | OOXML cell types, shared strings, dates, formula/storage compatibility |
| Safety boundary | Project-owned policy around the core | Upload limits, ZIP preflight, timeout, memory isolation, macro/external-link policy |
| Domain behavior | Project-owned adapter | Dianxiaomi headers, SKU lexemes, parent/variant grouping, category mapping |
| Product workflow | Application code | Import preview, error reporting, approval, persistence, media lifecycle |

Custom implementation of a commodity core is an exception. Approval requires evidence that the viable library-based systems fail a stated invariant or impose a disproportionate operational cost. “The package had a CVE,” “the package is large,” or “custom code benchmarked faster” is not sufficient unless the exact version, affected surface, comparable mitigations, and deployable configurations are documented.

## Gate Position and Sequence

The gate runs after requirements and repository discovery, before final architecture:

1. **Define the capability and invariants.** State correctness, security, compatibility, runtime, operational, licensing, and data-fidelity requirements.
2. **Discover candidates.** Include at least one maintained mature library, the strongest library-plus-wrapper configuration, and a custom/control option. Record why any obvious candidate is excluded.
3. **Verify current reality.** Use official documentation, installed package types/source when present, release provenance, and primary vulnerability/licence sources. Record exact versions and distribution sources.
4. **Design comparable systems.** Give each candidate the same required boundary controls. A package alone is not compared with a sandboxed custom service.
5. **Run the smallest decisive spike.** Use representative real data plus adversarial fixtures. Capture commands, inputs, output hashes/counts, elapsed time, and peak memory where applicable.
6. **Write the decision.** Identify the chosen system, rejected alternatives, surviving risks, exit strategy, owner, and revisit triggers.
7. **Approval gate.** Present the technology decision with the architecture. Do not proceed to MIU planning until approved.
8. **Re-verify.** Review, validation, dependency updates, and CI detect material drift or bypasses.

## Required Decision Artefact

Each triggered feature creates a local or committed `TECHNOLOGY-DECISION.md`. Application teams may keep workflow artefacts local, but the gate must retain a durable attestation that can be reviewed later. The project chooses one of two modes:

- **Committed mode:** store the full decision under the feature documentation.
- **Local workflow mode:** store the full decision in the tool workspace and commit only a non-sensitive attestation containing decision ID, chosen technology/version, evidence digest, approval date, and revisit triggers.

The artefact schema is:

```markdown
# Technology Decision: <capability>

## Context and invariants
## Commodity / safety / domain ownership split
## Candidates and exclusion reasons
## Third-party surfaces verified
## Comparable deployable configurations
## Spike protocol and reproducible evidence
## Decision and trade-offs
## Strongest objection and surviving risk
## Exit strategy
## Owner, approval, and revisit triggers
```

Required candidate fields:

| Field | Purpose |
|---|---|
| Exact version and source | Prevent comparison against stale or ambiguous releases |
| Maintenance and release provenance | Establish operational ownership and update route |
| Licence | Identify distribution obligations |
| Runtime/dependency footprint | Compare deployable cost, not package slogans |
| Required behavior evidence | Verify the exact APIs and guarantees the design depends on |
| Security surface and controls | Separate library defects from missing boundary policy |
| Correctness/compatibility evidence | Test real and edge-case inputs |
| Performance evidence | Use the same process limits and fixtures |
| Migration/exit cost | Avoid accidental lock-in |

## Canonical Cross-Tool Architecture

```text
dev-pipeline canonical policy + schema + verifier
                    |
          -----------------------
          |                     |
Claude command adapter     Codex skill adapter
          |                     |
          -------- decision artefact --------
                              |
                    architecture approval
```

The canonical module owns:

- policy wording and trigger rules;
- decision schema and templates;
- verifier behavior and fixture contract;
- versioned evaluation examples;
- workflow parity tests.

Tool adapters own only invocation syntax, context acquisition, and presentation. `AGENTS.md`, `CLAUDE.md`, or tool-specific skills point to the canonical gate rather than restating it.

## Enforcement Design

### Triggers

The gate is mandatory when a change:

- adds or replaces a runtime dependency;
- implements a parser, serializer, archive reader, protocol client, cryptographic primitive, storage engine, scheduler, queue, authentication mechanism, or other commodity infrastructure capability;
- introduces a new external service or SDK;
- replaces a mature dependency with custom code;
- materially changes a previously approved invariant or deployment environment.

Small application logic and ordinary use of an already approved dependency do not retrigger the full gate.

### Workflow checks

1. Phase 4 cannot finalize architecture without a valid decision artefact when a trigger matches.
2. The technical architect must list considered candidates as well as verified surfaces for the selected candidate.
3. The reviewer attacks candidate completeness, asymmetric protections, post-hoc justification, stale versions, and non-reproducible benchmarks.
4. Validation re-runs the verifier against the final dependency graph and implementation diff.
5. CI or pre-push may enforce committed attestations; local-only full artefacts remain outside application Git history.
6. Source-to-installed-plugin checks warn when an installed Claude/Codex adapter is stale relative to canonical dev-pipeline source.

### Verifier contract

The planned `verify-tech-choice` command accepts a changed-file set and project policy. It returns:

```ts
type TechnologyChoiceVerification = {
  triggered: boolean;
  triggers: string[];
  decisionId?: string;
  artefactPath?: string;
  evidenceDigest?: string;
  approved?: boolean;
  stale?: boolean;
  errors: string[];
  warnings: string[];
};
```

The command verifies structure, required fields, exact versions, evidence references, approval state, and revisit triggers. It does not score candidates or override human technical judgment.

## Deep-Module Boundary for the XLSX Pilot

The application should depend on a small project-owned interface, not on SheetJS, ExcelJS, or custom-parser types:

```ts
type WorkbookInput = {
  bytes: Uint8Array;
  fileName: string;
};

type WorkbookPolicy = {
  expectedSheet?: string;
  limits: WorkbookLimits;
  rejectMacros: boolean;
  rejectExternalLinks: boolean;
};

interface CatalogWorkbookIngestion {
  parse(input: WorkbookInput, policy: WorkbookPolicy): Promise<WorkbookGrid>;
}
```

Internal data flow:

```text
upload bytes
  -> format and ZIP safety preflight
  -> resource-limited parser worker
  -> parser-specific adapter
  -> normalized cell lexemes and workbook metadata
  -> Dianxiaomi domain adapter
  -> validated parents, variants, categories, stock, and media references
  -> import preview/persistence
```

The normalized boundary preserves both the typed value and original lexical representation where SKU, IDs, leading zeros, dates, or large integers could be damaged by coercion. Parser-specific objects never enter domain code.

## XLSX Pilot Candidate Set

“SheetJS” and the package named `xlsx` are the same product family. The relevant distinction is distribution/version, not two competing libraries.

| Candidate system | Parser core | Required project-owned controls | Initial status |
|---|---|---|---|
| A | Official SheetJS CE `xlsx` 0.20.3, vendored from the official distribution | Preflight, isolated worker, resource limits, normalized adapter | Front-runner hypothesis |
| B | `read-excel-file` current pinned release | Same controls and adapter contract | Lightweight alternative |
| C | ExcelJS current pinned release using its streaming/read APIs where applicable | Same controls and adapter contract | Compatibility/control candidate |
| D | Current Channel custom OOXML parser | Existing limits plus fuzzing, compatibility corpus, ownership budget | Control and possible exception |

Official evidence to re-verify during the spike:

- SheetJS Node installation and official tarball: <https://docs.sheetjs.com/docs/getting-started/installation/nodejs/>
- `read-excel-file` package documentation: <https://www.npmjs.com/package/read-excel-file>
- ExcelJS repository and streaming reader documentation: <https://github.com/exceljs/exceljs>

No candidate is approved merely by appearing in this table.

## Comparable XLSX Evaluation

All candidates run behind the same outer file-size check, ZIP preflight policy, worker timeout, and memory ceiling. The evaluation includes:

### Representative correctness corpus

- the supplied 312-row Dianxiaomi workbook;
- the six repository fixtures already used by the importer;
- parent/variant SKU preservation;
- shared strings, inline strings, numbers, booleans, blanks, dates, merged cells, and multiple sheets;
- leading zeros, large numeric identifiers, Unicode, formula cells, and styled-empty cells;
- output comparison at normalized-grid and final-domain-record boundaries.

### Adversarial corpus

- excessive ZIP entries, single-entry and total inflated size, and high compression ratio;
- truncated/corrupt ZIP, invalid CRC, malformed XML, deep nesting, DTD/entity declarations;
- macros, external links, unexpected content types, and unsupported encryption;
- excessive rows/columns and deliberately slow inputs.

### Measurements

- exact normalized output and import counts;
- false acceptance and false rejection by policy;
- elapsed time and peak resident memory under the same runtime limits;
- cold-start/package footprint for the target deployment;
- failure determinism and actionable diagnostics;
- licence, update, vulnerability-response, and vendoring implications.

The previous “bare ExcelJS accepts the bomb while custom code rejects it” result remains useful evidence about bare ExcelJS. It is not a fair decision between the deployable systems until ExcelJS is placed behind the same preflight and isolation boundary.

## Decision Rule for the XLSX Pilot

Start the spike with official vendored SheetJS CE 0.20.3 as the leading candidate because it offers a mature general-purpose OOXML core and avoids reliance on the stale npm-registry release. Select it only if the wrapped system satisfies the Channel invariants and produces compatible normalized/domain output.

If another library system gives materially better correctness, operational fit, or maintainability, choose that system. Retain the custom parser only if every viable library-based system fails a documented load-bearing invariant or creates a demonstrably disproportionate cost. That exception must include fuzzing, a compatibility corpus, a named ownership budget, and explicit unsupported-format behavior.

## HLD, LLD, and MIU Integration

The approved technology decision becomes an input to—not a substitute for—architecture:

1. **HLD:** component boundaries, trust boundaries, process isolation, data flow, failure modes, deployment constraints.
2. **LLD:** stable interfaces, normalized cell model, error taxonomy, limit configuration, worker protocol, adapter mapping.
3. **MIU breakdown:** test-spec units precede implementation units; shared interfaces precede parser adapters; final integration verification depends on all implementation units.

An implementation plan may not silently reopen the technology decision. A material change returns to the gate.

## Planned Delivery Slices

1. Define the canonical decision schema, template, and trigger vocabulary.
2. Integrate the gate into dev-pipeline Phase 4 and technical-architect output.
3. Add the verifier, fixtures, and reviewer/validator checks.
4. Add thin Claude Code and Codex adapters plus source/cache parity checks.
5. Run the Channel XLSX comparison spike under one harness.
6. Approve the XLSX technology decision and write a separate migration or retention implementation plan.

Each slice is independently reviewable. No parser migration belongs in slices 1–5.

## Acceptance Criteria

- A triggered architecture cannot be approved without a complete technology decision.
- The decision records at least one mature library system, a library-plus-controls configuration, and the custom/control option, or explains exclusions with primary evidence.
- Benchmarks apply equivalent security and runtime boundaries to every candidate.
- Workflow artefacts can remain local while a durable, non-sensitive decision attestation survives.
- Claude Code and Codex use the same canonical schema and verifier behavior.
- A stale installed adapter is detected.
- Application/domain code imports only the project-owned workbook interface.
- The XLSX pilot reproduces real import counts and normalized-output comparisons, not just parser microbenchmarks.
- The custom parser is neither removed nor blessed until the pilot decision is approved.

## Strongest Objection and Surviving Risks

The strongest objection is process weight: a mandatory comparison can slow small changes and encourage perfunctory documents. The trigger boundary and concise artefact mitigate this; ordinary use of an approved dependency does not reopen the gate, while high-cost infrastructure choices do.

Surviving risks:

- Candidate maintenance or vulnerability status can change after approval; revisit triggers and pinned versions reduce but do not remove this risk.
- A representative corpus never proves complete OOXML compatibility; production telemetry and regression fixtures must continue growing.
- Keeping full decisions local can weaken organizational memory; the committed attestation and evidence digest preserve minimum provenance without forcing tool-specific workflow files into product repositories.
- A library wrapper can grow into another hidden parser; review must keep safety policy and domain adaptation separate from OOXML interpretation.

## Audit

- Corrected the earlier overstatement from “the workflow was not run” to “current workflow provenance is unverified.”
- Distinguished SheetJS CE from the stale npm-registry `xlsx` release; they are not separate product candidates.
- Required comparisons of deployable systems with equivalent protection.
- Preserved an evidence-based path for custom code when libraries genuinely fail the invariants.
- Kept this document design-only: no workflow code, parser code, dependency, deployment, or branch state is changed.
