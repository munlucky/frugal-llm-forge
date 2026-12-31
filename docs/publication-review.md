# Publication review

## Scope

This review covers the proposed source tree and all five commits reachable from local refs at `28d747a`. No history was rewritten. The scan examined 45 unique blobs and five commit objects, including commit messages and identities. It checked private key headers, common provider token formats, credential assignments, personal paths, email addresses, legacy identifiers, copyright notices and binary content. Pattern matching cannot exclude every secret or establish ownership.

- The current tree contains text sources and configuration. The MIT notice is unchanged from the original commit. No model weights, compiled vendor libraries, credential files or matching secret values were found. Lockfile entries reference external packages.
- **History remains identifiable.** The author and committer metadata contain a username in a GitHub noreply address. Earlier scripts and a commit message retain an interpreter path specific to the original installation. An earlier sync script names retired backends. Publishing the existing history exposes these details even though the current files pass the content check. Confirm that disclosure is acceptable before publishing.
- The M4 Pro notes preserve historical observations. The repository does not include the raw prompt corpus or a new run. The comparison measures speed and cannot establish quality parity.

## Fermion terms and open questions

Evidence comes from [Fermion Research 0.3.46 on PyPI](https://pypi.org/project/fermion-research/0.3.46/) and the release's bundled `LICENSE-NEUTRINO-2.md` (Fermion Community License 1.1). Check the terms delivered with any other release separately.

- Sections 3 (item 5) and 6 permit benchmark reporting and require naming the model and Fermion Research. The benchmark notes and both guides include the attribution. This kit does not redistribute the covered materials. Bundling them would require a fresh distribution review.
- Sections 1 and 2 distinguish individual noncommercial and qualifying research or educational uses from organizational use. The small-organization route counts affiliates and requires both most recent fiscal year gross revenue and cumulative funding to be below US$1 million each. Commercial use under that route requires prior [registration](https://fermionresearch.com/phonon/register). Check eligibility with [Fermion](https://fermionresearch.com/deploy). No deployment eligibility was established here.
- **Naming remains unresolved.** Section 7 grants no trademark rights beyond the required attribution. The project name, package and command identifiers use the model name. This review found no separate permission covering public branding. Confirm the naming basis with the rights holder or review alternative branding before public distribution. An independence disclaimer alone does not establish permission.
- The separate SDK and NVIDIA runtime agreements were outside this review. No vendor approval, remote CI result or live service migration is implied.
