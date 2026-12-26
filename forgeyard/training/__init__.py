"""Fine-tuning (1.8.1, #41): training datasets and LoRA/QLoRA training jobs.

- `datasets`: the upload, its line-by-line check and the alpaca-to-chat conversion; files under `data_dir/datasets`.
- `jobs`: creating, listing and cancelling jobs, their events, and `startable`, what the training dispatcher (a later
  phase: the trainer image and the agent's training feature) places.
- `access`: who sees and acts on a dataset or a job: the rules of team-owned objects (forgeyard/teams.py).
"""
