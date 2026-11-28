# Retired evidence archives (W386626)

The 23 tracked archives listed below were removed from the repository tip by W386626, the repository evidence
cleanup. This dossier's Work, W385830, is closed. Its packet manifests, `checkpoint-inputs.json` files and closed
launch scripts still name these paths. Their exact bytes stay in Git history at commit
`105df39a846d4a3259fae31ca2ec476b8ca843b6`, which is on origin `main`.

## Restore at the original paths

From the repository root:

```sh
git fetch --no-tags origin 105df39a846d4a3259fae31ca2ec476b8ca843b6
git restore --source=105df39a846d4a3259fae31ca2ec476b8ca843b6 --worktree -- \
  'work/records/2026/11/finding-v12-native-provider-selection/evidence/*.tar' \
  'work/records/2026/11/finding-v12-native-provider-selection/evidence/*.tar.gz'
```

The two pathspecs match exactly these 23 archives at that commit, and nothing else. The restored files are
untracked at the tip. `git hash-object <path>` of each must print the blob below.

## The retired files

All are regular files (mode `100644`) under `evidence/` of this dossier: 178,647,898 bytes in total, 22 distinct
blobs. `readiness-386214/q2/source.tar` and `q4-preparation-386225/q2-launcher/source.tar` are the same blob.

| Path under `evidence/` | Bytes | Git blob | SHA-256 |
| --- | ---: | --- | --- |
| `attribution-386137/candidate.tar` | 634,880 | `a82765ee50ba054fbbd9202666bf934404b2e5a5` | `79b648fed4c6e2cb5abb40948fd8bc0089c249dd83143dfb7a5e83041332c4e1` |
| `correction-385982/candidate-files.tar.gz` | 1,118,818 | `437ccdcb16e546bb237ca5bdad31970bf384aec9` | `b6bb5371be3b1fa9ff1a027039a9ade989a7b63d0e4fac44e0513e3d411832ad` |
| `correction-385982/delta-files.tar.gz` | 140,018 | `efbdb7cf1a55b505a2271d19554eb62cefb39d59` | `8b3e0c8509b5162ef37c52bc6fd33621e2d3afd2a05fa3f30ce0b3159d3b77ed` |
| `correction-prompt-r1a/candidate-files.tar.gz` | 1,119,276 | `7fd64f58a0630b223509814b441baf1581875599` | `4c93e26d2825a422c069f447494c23fd5381cfb9fce83ffc2f35d8ab963e7d04` |
| `correction-prompt-r1a/delta-files.tar.gz` | 15,004 | `f57d1c10f79e4cf7baf12efa0b71c245219eab09` | `5f99a3a427d3ac0624cc4e0317f60ec5a1e3acdeac7e0bce015d46708159070e` |
| `credential-lifecycle-386081/candidate-files.tar.gz` | 144,713 | `f4cbb7733ba4117e1974ac9d8e6192a8379d8c66` | `938b2b9b561f72d7993f589f2fcd66f5ca6e6b4596109ec80326238dc6381c9b` |
| `i1-386158/before-diagnostic-candidate.tar` | 808,960 | `4f5f50bc936dc34787fe707fa5b407dd223a3f0f` | `bbd019aa81231fd550895ba5502d6dce7375aac65467212f96723ee8061385d8` |
| `i1-386158/candidate.tar` | 808,960 | `2b8395ca6f80e3f7ccdfd1a6087caf6fea75da65` | `e3656475c5594b7b1a350cdba2f1d6252a42e4da4323ce691148d50665261ccd` |
| `i2-386165/candidate.tar` | 1,720,320 | `9863783b8fedc2b165c9403eedd74a28ada4b3f2` | `87c3ba728e7fe75e649816a3bc44ae0bb6ff7bc6b3b915a84e70bbb495aa1627` |
| `implementation-385969/candidate-files.tar.gz` | 579,444 | `0038a29740ed137f7a11f05cfc061cd6bb4e3462` | `e500bba311453451ee9664448cee084ea643630f766d5032eb1df3918ae08c3e` |
| `implementation-385975/candidate-files.tar.gz` | 1,088,702 | `bd50f9a455cdc91efb025a912f4a973034d7b623` | `d33f9ef228331ff276bb816ad751d26936ecf8415204aebb6e86a96045f621b0` |
| `n4a-draft-386029/candidate.tar.gz` | 7,914 | `e2f9eae393f46ac25ac774388649b301298c06d3` | `74b13338aa06c6831e8d1a7a4b1763fdf554f32204776685cd0cc0b8251f8451` |
| `n4a-join-386051/candidate-files.tar.gz` | 287,160 | `e724f4d0510847c696f868772fe15745ad837a4c` | `713112419c0e76c48788308ceefdc94c3146043bbf130468e7a6ae22254822f0` |
| `n4a-join-386051/initial-candidate-dd2b1636/candidate-files.tar.gz` | 280,791 | `acbfa83daf523b827166ce48a46946f030aafa27` | `a792cfb57d9a4f6dbc96b7dd7b1335d6f612a302bce2dd5f078932022aaa96c1` |
| `n4b-386105/candidate-files.tar.gz` | 21,279 | `90bc8c3f6f8fbeff3d7dd7aab2f85ffad6115b0f` | `5190bf5b101dc41f0a0345894b4891d2d299e12a8976c1a325c4afa165ff1e5c` |
| `phase-ending-386207/candidate.tar` | 31,488,000 | `e028070dc037a73da3317cf38b3c78ec8bd343be` | `1c2979d45ec4f7d39300f19f25d6c3763fd49105cfb968c7b9f3824b11900f25` |
| `q2-phase-ending-386207/source.tar` | 30,371,840 | `5bf71a41bdf6ffa9aabf5dc110dd7327ae0a1e25` | `0e85ea4ee278a22125ecc1e1706e7852bb8e49555f80cbb20fc6da2c7c7561f6` |
| `q4-preparation-386225/q2-launcher/source.tar` | 30,423,040 | `b847ab8bf91fbf95a596595baca5432f3b1680c1` | `62d16e54faeab1678e1ceed5a78ec760c04e8e76c9940e435de435717a5059f7` |
| `readiness-386214/q1/context.tar` | 839,680 | `ed0ecea8258c7967b5f21aa053c135b056130be9` | `5a6394c02c45426c2e0407950c5f1dba1206b8e911e660e10e86be8ddc8b9cf3` |
| `readiness-386214/q1/source.tar` | 30,423,040 | `f7998b29181e8e6c4136f7c55f80050790968d5f` | `b9b4eb07760e34bc5094a9d711162d55fc04eefcef04ac6d4aaa29522778a495` |
| `readiness-386214/q2/source.tar` | 30,423,040 | `b847ab8bf91fbf95a596595baca5432f3b1680c1` | `62d16e54faeab1678e1ceed5a78ec760c04e8e76c9940e435de435717a5059f7` |
| `service-tier-386089/candidate-files.tar.gz` | 54,951 | `6a37826c5a343848bd89d258ec9d821563c8b6c6` | `8563be759cde8ab13abf5b2440f8532c35a2d68553626a0f30fdd04bef9f9d0a` |
| `uncertainty-386214/candidate.tar.gz` | 15,848,068 | `5c9df46a194a7a0c178464827b130ca8fbfc8a10` | `4033a3529bc3eb128a513dbe26a222e74d4f13fd73ed48582bd5b88ef0ce0099` |
