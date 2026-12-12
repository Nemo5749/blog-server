---
name: code-review
description: "Review a GitHub pull request, branch, or uncommitted changes against repository standards and the issue or acceptance criteria. Use for PR review, stage acceptance, or a review since a specified Git ref."
---

# Code Review

Review the changes along two axes. Standards checks documented project rules. Spec checks the requested behavior and acceptance criteria.

## 1. Identify the review scope

- For a GitHub PR, use its actual diff and target branch. If the PR is unavailable, use the base and head refs supplied by the user.
- For a committed range, verify the refs with `git rev-parse --verify` and use `git diff <base>...<head>` against their merge base. Ask for the base if it cannot be established.
- For uncommitted changes or stage acceptance, review `git diff HEAD` for tracked changes and inspect files listed by `git ls-files --others --exclude-standard`. Check both sources before reporting an empty review.

State which PR, range, or worktree you reviewed. Keep review actions read-only and return findings to the user. Posting a review, approving a PR, and editing files are separate actions.

## 2. Identify the spec

Use acceptance criteria supplied by the user, then the linked issue, the PR description, or a matching project document. Stage acceptance criteria in the conversation can serve as the spec. If none is accessible, complete Standards and mark Spec as unavailable.

## 3. Identify the standards

Read the project rules in `README.md` and any applicable `AGENTS.md`, `CONTRIBUTING.md`, `CODING_STANDARDS.md`, or `docs/` guidance. For changes touching the corresponding areas, check static Astro output, relative Markdown image and internal link paths, and the separation between GitHub Actions builds and Caddy-only runtime on GCP.

Use the following Fowler code smells as heuristics. Apply the documented repository rules first, and report a smell only when it has a concrete impact on the change.

Each smell reads *what it is* → *how to fix*; match it against the diff:

- **Mysterious Name**: a function, variable, or type whose name doesn't reveal what it does or holds. → rename it; if no honest name comes, the design's murky.
- **Duplicated Code**: the same logic shape appears in more than one hunk or file in the change. → extract the shared shape, call it from both.
- **Feature Envy**: a method that reaches into another object's data more than its own. → move the method onto the data it envies.
- **Data Clumps**: the same few fields or params keep travelling together (a type wanting to be born). → bundle them into one type, pass that.
- **Primitive Obsession**: a primitive or string standing in for a domain concept that deserves its own type. → give the concept its own small type.
- **Repeated Switches**: the same `switch`/`if`-cascade on the same type recurs across the change. → replace with polymorphism, or one map both sites share.
- **Shotgun Surgery**: one logical change forces scattered edits across many files in the diff. → gather what changes together into one module.
- **Divergent Change**: one file or module is edited for several unrelated reasons. → split so each module changes for one reason.
- **Speculative Generality**: abstraction, parameters, or hooks added for needs the spec doesn't have. → delete it; inline back until a real need shows.
- **Message Chains**: long `a.b().c().d()` navigation the caller shouldn't depend on. → hide the walk behind one method on the first object.
- **Middle Man**: a class or function that mostly just delegates onward. → cut it, call the real target direct.
- **Refused Bequest**: a subclass or implementer that ignores or overrides most of what it inherits. → drop the inheritance, use composition.

## 4. Report findings

Use the same diff for both passes. The current session can run both passes. Where delegation is available and permitted, each pass can run in a fresh sub-agent with the diff and relevant source documents.

- **Standards** cites the repository rule and the affected file and line. Label code smells as judgment calls. Leave routine formatting and syntax checks to the existing tooling.
- **Spec** cites the acceptance criterion and the affected file and line for missing, partial, incorrect, or out-of-scope behavior. State which relevant results were verified and which still need verification.

Use the headings `## Standards` and `## Spec`. Put blocking findings first within each section. State when an axis has no findings or could not be assessed.
