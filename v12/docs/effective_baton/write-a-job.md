# Write a Job: the brief in the objective, or in the repository

A Job's objective is its whole brief: up to 32768 characters (32 KiB), so filing work needs no project commit and no temporary file. The brief holds the observed facts, a repro idea, design questions, detailed acceptance and what is out of scope. Keep the title short and each acceptance criterion to one line (at most 1024 characters, at most 32 criteria); the detail belongs in the objective, not in more or longer criteria.

Status, the Jobs list and the TUI list show a long objective's first lines and its length; `job status J`, the TUI Details and the worker's task carry the full text.

A brief longer than 32 KiB, or one you want reviewed and versioned next to the code it describes, goes into a file in the project repository that the objective names. When a request is refused for its length, shorten the objective or move the detail into such a file; do not split it into more or longer criteria.

The worker sees only the Job's source commit. Commit the brief first, bring that commit into the instance, then create and schedule the Job on it:

```sh
git add docs/briefs/search-filter.md && git commit -m 'Brief: search filter'
baton-v12-stack instance repository update --instance I
baton-v12-stack job create --instance I --request-id K --title 'Search filter' \
  --objective 'Next and previous match visit only visible rows. Brief: docs/briefs/search-filter.md.'
baton-v12-stack job schedule J --instance I --template implementation-review/4 --task 'Search filter' \
  --source-commit C --job-scope src/search --test-scope tests/search \
  --acceptance 'Meets the acceptance in docs/briefs/search-filter.md.' \
  --acceptance 'After filtering to one project, next and previous match visit only visible rows.' \
  --request-file search-request.json
```

`C` is the commit that holds the brief (or a later one). A brief committed after `C` is not in the worker's checkout.

A research or design step fits the same pattern: it writes its result to a file in the repository, and the next Job's objective names that committed file.

To change the text of a Job whose Run was cancelled or failed, see [redo work in a new Job](redo-work.md).
