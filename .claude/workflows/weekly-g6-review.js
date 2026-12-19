export const meta = {
  name: 'weekly-g6-review',
  description: 'Goal G6 weekly review: audit night receipts, targeted literature, propose next week single-variable change',
  whenToUse: 'Once a week (owner-triggered) after several night_v2 runs on socreateai-agora-hermes-node1',
  phases: [{ title: 'Review' }, { title: 'Propose' }],
}
// args: { nights: "list of verified_runs/night_v2_* dirs to read" } (optional)
const NIGHTS = (args && args.nights) || 'the last 7 verified_runs/night_v2_* directories'
const VM = 'VM socreateai-agora-hermes-node1 (zone us-east4-b, project gen-lang-client-0625573011), base dir /mnt/disks/disk-socrateai-local-1/agora_control; read-only, use gcloud compute ssh'
phase('Review')
const [audit, lit] = await parallel([
  () => agent(`Goal G6 of ~/xdev/AgoraSwarmHermes (GOALS.md, docs/LL.md LL-21..23). On the ${VM}, read MORNING_SUMMARY.md and every report.json of ${NIGHTS}. Look for measurement errors: train/test family leakage, control arm not equal, eval too small, promotions with proven_better false reported as gains, queue steps that failed but look ok. Change nothing. Return a short list of findings with file paths and numbers.`, { label: 'audit receipts', phase: 'Review' }),
  () => agent('Targeted literature (alphaXiv/arXiv, 2025-2026): RLVR and verifier-filtered self-training for small (1.5B-8B) instruct models in the low-data regime; LoRA settings that avoid forgetting (KL anchor, rehearsal, low lr); best-of-n reranking with a learned verifier. Return at most 8 papers with link, one-line finding and how it applies to a shared Tesla T4 with 7.5 GB free.', { label: 'literature', phase: 'Review' }),
])
phase('Propose')
return await agent(`Goal G6 (JEPA-X >= 0.70, GWAYA >= 0.75 on bank v2; one variable per night, LL-22; kill: 3 nights without promotion -> change base or data). Audit:\n${audit}\n\nLiterature:\n${lit}\n\nPropose next week's plan in French: for each night, ONE variable to change, the exact run_night_queue_v2.sh / run_verified_selftrain.py arguments, and the expected effect with its uncertainty. Flag anything that needs the owner's decision (base change, threshold change). Change nothing.`, { label: 'next week', phase: 'Propose' })
