# Owner Start after a failed implementation continuation

Job a73 retains d845b105 from attempt 1 and 17cf0d1d from attempt 2. The latter commit is the checkout HEAD and its proposal records verification-failed. Start recorded the owner request a73-compare-12-v1, then refused on the current-checkpoint HEAD comparison. Implementation episode 2 remained current.

A disposable manager with simulated providers reproduced this sequence. The fixture published and reviewed a first implementation, started a second implementation which committed a change failing verification, and requested implementation again using the owner CLI. Before that request the line was correction-ready, its recorded checkpoint still named the first head, and the checkout held the second. The third Start raised ProfileRefusal and the episode stayed unchanged. The original field checkpoint pointer was not read directly.

A correction should prove the second head belongs to the exact settled producer before allowing implementation to continue. Preserve both revisions and the earlier verdict. Reject ambiguous or foreign heads and prove an exact replay admits just one new attempt. A failed-verification revision cannot inherit integration eligibility.
