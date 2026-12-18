# Pipeline records

Copies of embodied-ai-workloads' pipeline records: each composed placement of a
drone autonomy pipeline per machine, as embodied-ai-schemas `PipelineResult`
records. `models/pipeline_records.py` reads them, and a mission that names a
record (`pipeline_record` in `missions.json`) adds the measured stages' power
to the compute option's baseline.

| File | What |
|---|---|
| `isr_quadrotor.json` | the ISR pipeline: IMU (ESKF, 200 Hz), VIO (MSCKF, 20 Hz), multi-target tracking (20 Hz) and control (the MPC step, horizon 20, 100 Hz) measured; detection and mapping not yet |
| `isr_quadrotor.source.json` | the repository, path and commit the copy was taken from |

To update a copy from embodied-ai-workloads' main: resolve the commit that last
changed the file, download the file at that commit, and record the same commit
in its `.source.json`, so the copy and its provenance always agree:

```sh
sha=$(gh api 'repos/branes-ai/embodied-ai-workloads/commits?path=results/pipelines/isr_quadrotor.json&per_page=1' \
    --jq '.[0].sha')
gh api "repos/branes-ai/embodied-ai-workloads/contents/results/pipelines/isr_quadrotor.json?ref=$sha" \
    -H 'Accept: application/vnd.github.raw' > models/data/pipelines/isr_quadrotor.json
echo "$sha"   # the commit for isr_quadrotor.source.json
```

Then run the model tests and `python3 models/estimate.py --mission isr`.
