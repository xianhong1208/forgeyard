// Keys whose Traditional Chinese text is rightly the same as the English one, or has no Chinese character:
// product and vendor names, units, protocol words. The parity test lets these through; every other zh-TW value
// must contain Chinese, so an English string pasted in by mistake (or left untranslated) fails it.
export const SAME_IN_BOTH: readonly string[] = [
  // 1.8.1 (#581): dataset formats, chat roles and LoRA's own words as the API and Hugging Face write them; "auto"
  // is the value the API takes.
  "training.chart.axis.epoch",
  "training.chart.xEpoch",
  "training.chart.epochHead",
  "training.event.gpus",
  "training.est.part.logits",
  "training.ds.format.chat",
  "training.ds.format.alpaca",
  "training.role.system",
  "training.role.user",
  "training.role.assistant",
  "training.form.auto",
  "training.hp.lora_rank",
  "training.hp.lora_alpha",
  "training.hp.lora_dropout",
  "fleet.machineKind.nvidia",
  "fleet.machineKind.amd-gpu",
  "fleet.machineKind.amd-apu",
  "fleet.legend.forgeyard",
  "fleet.cpu",
  "machines.way.docker",
  "addmachine.where.docker", // #685: the product name
  "machines.ram",
  "machines.agent",
  "serving.perGpu",
  "serving.ram",
  "enginetrial.gpu",
  "machine.workloadLine",
  "usage.gpu.chip.cpu",
  "keys.connect.block.continue",
  "keys.connect.block.langchain",
  "keys.connect.block.llamaindex",
  "keys.connect.block.agents",
  "keys.connect.block.codexConfig",
  "machine.health.xid", // 1.6.9 (#191): "Xid 79, 48", NVIDIA's name for the error
  "addmodel.fact.adapter", // 1.7.2 (#471): "Adapter", kept in English (GLOSSARY.md)
  "fleet.task.adapter",
  "deploy.change.adapters",
  "deploy.adapters.title",
  "deploy.adapters.rank",
  "deployment.gw.adapters",
  "deployment.gw.adapterOf", // 1.7.2 (#471): "LoRA adapter", kept in English (GLOSSARY.md)
];
