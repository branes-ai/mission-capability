# Pipeline records

Copies of embodied-ai-workloads' pipeline records: each composed placement of a
drone autonomy pipeline per machine, as embodied-ai-schemas `PipelineResult`
records. `models/pipeline_records.py` reads them, and a mission that names a
record (`pipeline_record` in `missions.json`) adds the measured stages' power
to the compute option's baseline.

| File | What |
|---|---|
| `isr_quadrotor.json` | the ISR pipeline: IMU (ESKF, 200 Hz), VIO (MSCKF, 20 Hz) and multi-target tracking (20 Hz) measured; detection, mapping and control not yet |
| `isr_quadrotor.source.json` | the repository, path and commit the copy was taken from |

To update a copy from embodied-ai-workloads' main, then record the commit in its
`.source.json`:

```sh
gh api repos/branes-ai/embodied-ai-workloads/contents/results/pipelines/isr_quadrotor.json \
    -H 'Accept: application/vnd.github.raw' > models/data/pipelines/isr_quadrotor.json
gh api repos/branes-ai/embodied-ai-workloads/commits?path=results/pipelines/isr_quadrotor.json \
    --jq '.[0].sha'
```

Then run the model tests and `python3 models/estimate.py --mission isr`.
