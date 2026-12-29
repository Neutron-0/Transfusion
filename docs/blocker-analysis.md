# Concrete Blocker Analysis for the 285 `['&T', 'self_method']` Functions

Analyzed all **285** production functions across `Neutron-0/rewind` (`81bc546`), `Neutron-0/Rustrict` (`6cf518e`), `Spine` (`92efabd`), and `Dex` (`81d3ed9`) that previously carried only the broad `['&T', 'self_method']` label.

## Concrete Errors Ranked by Functions Unlocked Alone

| Rank | Unlocked Alone | Total Occurrences | Concrete Error | 5 Example Functions |
|---:|---:|---:|---|---|
| 1 | **7** | 177 | `returns a reference (&T / &[T] / &str)` | `Spine/git-alternative/apps/spine-cli/src/ops_credentials.rs:350 OsCredentialManager::active_provider_name`; `Spine/github-alternative/backend/apps/spine-api/src/db/postgres.rs:104 PgDatabase::pool`; `Dex/tools/computer_use.rs:34 ComputerUseTool::id`; `Dex/tools/computer_use.rs:38 ComputerUseTool::name`; `Dex/tools/screen_wait.rs:49 WaitMode::id` |
| 2 | **6** | — | `ready_or_other` (no blocker found in simple scan; scalar/struct `&self` methods) | `Spine/git-alternative/crates/spine-cluster/src/durability.rs:41 DurabilityPolicy::required_replicas`; `Spine/git-alternative/crates/spine-cluster/src/durability.rs:45 DurabilityPolicy::is_satisfied`; `Spine/git-alternative/crates/spine-cluster/src/node.rs:110 NodeCapacity::can_reserve`; `Spine/git-alternative/crates/spine-net/src/auth.rs:54 Role::can_read`; `Dex/native/pet_window.rs:24 WorkArea::width` |
| 3 | **5** | 154 | `receiver type not found in simple struct/enum scan (tuple struct / cross-crate)` | `Spine/git-alternative/crates/spine-cluster/src/fencing.rs:32 OwnershipEpoch::next`; `Spine/git-alternative/crates/spine-cluster/src/fencing.rs:36 OwnershipEpoch::value`; `Spine/git-alternative/crates/spine-migration/src/git_format/oid.rs:26 GitOid::is_zero`; `Spine/git-alternative/crates/spine-protocol/src/frame.rs:182 FrameFlags::bits`; `Spine/git-alternative/crates/spine-protocol/src/frame.rs:190 FrameFlags::contains` |
| 4 | **5** | 46 | `receiver type has a String field` | `Spine/git-alternative/crates/spine-migration/src/git_format/tree.rs:23 GitTreeEntry::is_tree`; `Spine/git-alternative/crates/spine-migration/src/git_format/tree.rs:27 GitTreeEntry::is_executable`; `Spine/git-alternative/crates/spine-migration/src/git_format/tree.rs:31 GitTreeEntry::is_symlink`; `Spine/git-alternative/crates/spine-migration/src/git_format/tree.rs:35 GitTreeEntry::is_submodule`; `Dex/voice/profile.rs:119 LanguageProfile::sanitized` |
| 5 | **5** | 61 | `receiver type has concurrency/DB/time/UUID field` | `Dex/activity/bus.rs:21 ActivityBus::publish`; `Dex/attention/diagnostics.rs:58 AttentionDiagnostics::set_state`; `Dex/attention/diagnostics.rs:64 AttentionDiagnostics::set_mode`; `Dex/logging.rs:97 FileLogger::flush`; `Dex/voice/capture.rs:261 AudioCaptureHandle::is_capped` |
| 6 | **2** | — | `returns unsupported type ([u8; 32])` | `Spine/git-alternative/crates/spine-net/src/identity.rs:55 SpineIdentity::to_bytes`; `Spine/git-alternative/crates/spine-net/src/identity.rs:65 SpineIdentity::public_key_bytes` |
| 7 | **2** | 44 | `receiver type has a Path/PathBuf field` | `Spine/git-alternative/crates/spine-object-store/src/pack.rs:167 PackWriter::object_count`; `Spine/git-alternative/crates/spine-object-store/src/pack.rs:281 PackReader::object_count` |
| 8 | **1** | 44 | `receiver type has a Vec field` | `Dex/voice/vad.rs:113 SilenceDetector::speech_detected` |
| 9 | **1** | — | `returns unsupported type ((i32, i32))` | `Dex/native/uia.rs:25 UiElementRect::center` |
| 10 | **1** | — | `returns unsupported type ([u8; LOOSE_HEADER_SIZE])` | `Spine/git-alternative/crates/spine-format/src/lib.rs:51 LooseHeader::serialize` |

*(Other multi-blocker occurrences across the 285 functions: `receiver type has an Option field` = 41, `calls std collection/slice method on field` = 34, `receiver type has a Map/Set field` = 16, `takes extra borrowed parameter (&T)` = 13, `returns unsupported type (PathBuf)` = 7.)*
