# Vendored from yoonju04/SIL_HACKATHON

`tecs-run` is not on origin. These files are copied from branch `inter_final` at `e4a35e5a6a762f2cbcc48b2682116f594816f641`, which contains `pipeline/08_carla_paired_run/av_stack/` (MPC, LQR, fault injection, supervised handover).

Copied, unmodified except that they live under this folder:

- `av_stack/mpc_controller`
- `av_stack/lqr_controller`
- `av_stack/planner`
- `av_stack/integration/fault_injection.py`
- `av_stack/integration/supervised_lateral.py`
- `av_stack/integration/episode.py`
- `av_stack/integration/behavior_control.py`
- `av_stack/integration/speed.py`
- `av_stack/integration/carla_io.py`

Not copied: TransFuser / TCP weights, Bench2Drive, the PDM agent. `run_capture.py` drives the vendored MPC→LQR stack on a map route and injects `MPCFaultInjector` itself.

Third-party notices: `av_stack/THIRD_PARTY_NOTICES.md`.
