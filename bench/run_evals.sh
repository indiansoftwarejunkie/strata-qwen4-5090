#!/bin/bash
cd "${BENCH_DIR:-$(dirname "$(readlink -f "$0")")}"
export HF_HOME="${HF_HOME:-$PWD/hf}" HF_ALLOW_CODE_EVAL=1 TOKENIZERS_PARALLELISM=false
L=${LM_EVAL:-lm_eval}
run() { # name port task extra...
  name=$1; port=$2; task=$3; shift 3
  echo "=== $name START $(date +%T)" >> evals.log
  $L run --model local-chat-completions --model_args model=qwen4-35b-a3b-strata,base_url=http://127.0.0.1:$port/v1/chat/completions,num_concurrent=1,max_retries=2,tokenized_requests=False,timeout=7200 \
     --tasks $task --apply_chat_template --log_samples --output_path results/$name --include_path tasks --confirm_run_unsafe_code "$@" > logs-$name.txt 2>&1
  echo "=== $name END rc=$? $(date +%T)" >> evals.log
  tail -n 14 logs-$name.txt | grep -E "^\|" >> evals.log
}
# Ports: 30001 no-thinking, 30002 thinking, 30003/30004 same but with 'stop' stripped (HumanEval only; see think_proxy.py). humaneval_chat is our own chat-API variant (tasks/humaneval_chat): lm-eval's
# humaneval_instruct needs an assistant prefill the chat API doesn't support and scored every sample 0.
# non-thinking
run gsm8k_nothink    30001 gsm8k       --num_fewshot 5 --fewshot_as_multiturn --gen_kwargs max_gen_toks=1024,temperature=0
run ifeval_nothink   30001 ifeval      --gen_kwargs max_gen_toks=1280,temperature=0
run mmlupro_nothink  30001 mmlu_pro    --limit 0.05 --num_fewshot 5 --fewshot_as_multiturn --gen_kwargs max_gen_toks=2048,temperature=0
run humaneval_nothink 30003 humaneval_chat --gen_kwargs max_gen_toks=1024,temperature=0
# thinking (subsets, long generations)
run gsm8k_think      30002 gsm8k       --num_fewshot 5 --fewshot_as_multiturn --gen_kwargs max_gen_toks=12000,temperature=0.6,top_p=0.95
run mmlupro_think    30002 mmlu_pro    --limit 0.02 --num_fewshot 0 --gen_kwargs max_gen_toks=14000,temperature=0.6,top_p=0.95
run humaneval_think  30004 humaneval_chat --gen_kwargs max_gen_toks=14000,temperature=0.6,top_p=0.95
echo "=== ALL DONE $(date +%T)" >> evals.log
