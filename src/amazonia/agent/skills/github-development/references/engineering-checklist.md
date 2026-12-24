# Engineering checklist

Plan one observable behavior at a time. Record the acceptance criterion,
example, open questions and relevant decisions in the project plan.
For bugs match the approved failure on the unchanged base before editing.
An infrastructure failure does not establish reproduction. For features
check the new behavior and existing boundaries. For refactors establish
a passing baseline and preserve caller-visible contracts. Keep verification
inputs protected and review the exact patch against independent receipts.
If the candidate changes, rerun the checks before relying on the receipt.
Use the read-only github-development reference references/engineering.md
for the full playbooks.
