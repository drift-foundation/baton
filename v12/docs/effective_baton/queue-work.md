# Queue work while the pool is busy

Suppose you want a search feature while the pool is already working on three other changes. Capture the objective as a parked Job. Use its Job ID for discussion, labels, and prerequisites. Parking gives you a place to refine the request before choosing a source revision.

When you want it queued, schedule the Job's first Run with `job schedule J`. Supply the full Git commit available in the project's registered source, the allowed paths, and an observable acceptance criterion. For search, that might be “after filtering to one project, next and previous match visit only visible rows.” Keep the request file. If the manager replies `pending`, retry with the same file and operands to collect the receipt. You can schedule while workers are occupied. Baton can assign the eligible phase when capacity becomes available. [Scheduling command and operands](../PROJECT-JOB-ADMISSION.md)
