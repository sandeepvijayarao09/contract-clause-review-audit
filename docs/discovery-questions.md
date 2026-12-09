# Mock discovery call: finding the first use case

A question list for a first call with a legal or contracts team that is considering an AI contract-review tool.
Goal of the call: pick **one** narrow first workflow where value can be measured within a few weeks, and learn
what an error would cost there. Not a sales script; most questions are open, and the order adapts to the answers.

## 1. The work today
1. Walk me through the last contract you reviewed end to end. Where did the time go?
2. Which contract types come through most often (NDAs, MSAs, vendor/SaaS, distribution, licences)? Rough monthly volume?
3. Which clauses do you always check, whatever the contract? Which ones do people skip when they are busy?
4. Do you review your own paper, the counterparty's paper, or both? How different is the work?
5. Where do the answers end up: a checklist, an email to the business, a CLM field, a memo?

## 2. Where errors hurt
6. Tell me about a clause someone missed. What did it cost and how was it found?
7. Which misses would be serious (uncapped liability, auto-renewal, change of control, non-compete)? Which are just annoying?
8. Would you rather the tool flag ten things you dismiss in seconds, or miss one? Where is that line for you?
9. Who signs off on a reviewed contract, and what would they need to see to trust a machine-assisted review?
10. Are there regulatory or client obligations (privilege, data residency, outside-counsel guidelines) that limit tools?

## 3. Picking the first use case
11. If this tool did one thing well next month, what should it be?
12. Is there a backlog (e.g. "find every contract with a change-of-control clause before the acquisition")? Due when?
13. Who asks your team questions about signed contracts (sales, finance, procurement)? How are they answered now?
14. How would we know it worked: hours saved, turnaround time, issues caught, fewer escalations?
15. Can we get 30-50 already-reviewed contracts with your team's conclusions, to measure accuracy before anyone relies on it?

## 4. Data, systems and access
16. Where do signed contracts live (CLM, SharePoint, drive, email)? What format: native files or scans?
17. Who would need access, and what must never leave your environment?
18. Do you need an audit trail of who asked what and what the tool answered? Who would read it, and how often?
19. What existing tools (CLM, e-signature, matter management) would this need to fit into?

## 5. Adoption and ownership
20. Who on your team would try it first, and who will be the hardest to convince? Why?
21. What happened with the last tool your team adopted or abandoned?
22. Who owns the decision and the budget? What would a successful pilot need to show them?

## After the call
Write down: the chosen workflow, the 3-5 clause types that matter, the cost of a miss vs a false alarm (it sets the
eval weights, see `taxonomy.py`), the success metric, and the evaluation set the team can provide. If no labelled
set exists, the first deliverable is building one with them, not the model.
