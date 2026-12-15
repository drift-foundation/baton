# Finish and archive a change

After review accepts a candidate, integrate it into the target repository and use `job record-integration J` to record the published commit against that candidate. A reviewer accepting the change and the target repository containing it are two separate facts.

If an owner completes a Job through manual recovery, `job mark-done J` records a successful owner disposition. Give the reason and the evidence that establishes success. Use `manager archive-work` when you want the completed Job, with all of its Runs, out of the default view; Runs are never archived on their own. The archive receipt records that visibility change and preserves the outcome and attempt history. `baton-v12-stack job record-integration --help` and `baton-v12-stack manager archive-work --help` list their operands.
