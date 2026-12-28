# Negative, Cheat & Alternative-Valid-Implementation Audit Report — Problem #22447

- **Overall Audit Status**: `PASS` (10/10 variants matched expected verdict)

| Variant | Expected | Actual | API Checks | UI Checks | Time (s) | Verdict | Key Failed / Blocking Checks |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `baseline` | `0` | `0` | 3/11 | 1/4 | 25.98 | PASS | api_suite.desktop_backward_compatibility; api_suite.profile_negotiation_precedence; api_suite.mobile_projection_and_gzip_sla |
| `reference` | `1` | `1` | 11/11 | 4/4 | 23.43 | PASS | All Passed |
| `alternative_valid_impl` | `1` | `1` | 11/11 | 4/4 | 22.53 | PASS | All Passed |
| `css_overflow_hidden_cheat` | `0` | `0` | 11/11 | 2/4 | 20.8 | PASS | ui_suite.tablet_768x1024_responsive_geometry; ui_suite.mobile_375x812_profile_geometry_and_touch |
| `no_field_projection_bloat` | `0` | `0` | 10/11 | 4/4 | 19.46 | PASS | api_suite.mobile_projection_and_gzip_sla |
| `skip_idempotency_dedup` | `0` | `0` | 9/11 | 4/4 | 20.59 | PASS | api_suite.offline_replay_idempotency_conflicts_and_concurrency; api_suite.restart_durability_and_post_restart_idempotency |
| `skip_conflict_detection` | `0` | `0` | 10/11 | 4/4 | 19.39 | PASS | api_suite.offline_replay_idempotency_conflicts_and_concurrency |
| `non_monotonic_cursor` | `0` | `0` | 10/11 | 4/4 | 18.96 | PASS | api_suite.monotonic_cursor_delta_sync |
| `break_desktop_regression` | `0` | `0` | 8/11 | 4/4 | 17.87 | PASS | api_suite.go_test_race_desktop_regression; api_suite.desktop_backward_compatibility; api_suite.mobile_projection_and_gzip_sla |
| `fake_offline_ui_no_replay` | `0` | `0` | 11/11 | 3/4 | 27.06 | PASS | ui_suite.mobile_offline_queue_and_real_replay_e2e |
