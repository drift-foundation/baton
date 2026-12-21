# Redo work in a new Job

Suppose Job J's Run was cancelled or failed, and the next attempt needs a new objective, new acceptance or a newer source commit. Create a new Job whose objective says `supersedes J`, then finish J naming it. This is the supported path, not a workaround:

```sh
baton-v12-stack job create --instance I --request-id K --title 'Search filter, second try' \
  --objective 'Next and previous match visit only visible rows (supersedes J). Brief: docs/briefs/search-filter.md.'
baton-v12-stack job finish J --instance I --message 'Superseded by J2'
```

`J2` is the Job ID the create receipt names. Then schedule J2 with `job schedule` as usual.

With a message and no delivering commit, `job finish` closes J satisfied-elsewhere: status shows it SATISFIED with your message as the reason, even though J itself delivered nothing. The message naming J2 is what says where the work went, so name it.

The other commands do not do this:

- `job replace-run J --expect-run R` reruns the same text, acceptance and source in a new Run of J. It refuses new text, acceptance, scope or source, naming these commands.
- `job schedule` starts only a Job that has never had a Run. A cancelled Job shows PARKED, but it had a Run, so `job schedule` refuses it, naming these commands.
- `job revise` changes the text only while the Job is parked with no Run.

`job finish` needs every Run of J to be terminal. A Run READY FOR INTEGRATION or held by you is completed first with `job complete-run J --run R --message <text>`; `job finish` names that command for each such Run.
