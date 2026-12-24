# shellcheck shell=bash
# =============================================================================
#  Which LLM this pod runs, and whether it has a chat. Sourced by start.sh, after
#  comfy-config. Sets CHAT and the LLM_* and MMPROJ_* variables. Returns 1, after
#  saying why, on a setting that cannot be used.
#
#  In this order:
#    1. The environment. With LLM_URL set, the LLM is the environment's alone: nothing
#       below is mixed with it. Without it, any other of these variables that is set
#       replaces that one value of the LLM chosen below.
#    2. The config's "chat" block (comfyforge.app writes it):
#         "chat": { "enabled": false }          no chat and no LLM (CHAT=off)
#         "chat": { "llm": "none" }             a chat with no LLM here (LLM_URL=none)
#         "chat": { "llm": { "urls": [...], "sha256": [...],
#                            "mmprojUrl": "...", "mmprojSha256": "...",
#                            "ctx": 98304, "parallel": 2, "args": "..." } }
#       Only "urls" is required. Never a secret: a config is a public link.
#    3. The image's own LLM: "template_default" of presets/index.json.
# =============================================================================

_llm_preset_dir="${LLM_PRESETS_DIR:-/opt/arthouse-stack/presets}"

_llm_set() {  # _llm_set <variable> <value>: only where the environment has none
    [[ -n "${!1:-}" ]] || printf -v "$1" '%s' "$2"
    export "${1?}"
}

# The problem with the block, or nothing. Text values stay on one line.
_llm_check='
def line: type == "string" and (test("[[:cntrl:]]") | not);
def link: line and test("^https?://\\S+$"; "i");
def hash: line and test("^[0-9a-fA-F]{64}$");
# As the text the variable takes: 1e5 and 98304.0 are numbers start.sh does not read.
def count: type == "number" and (tostring | test("^[1-9][0-9]{0,8}$"));
(if .chat == null then {} else .chat end) as $c
| if ($c | type) != "object" then "chat must be an object"
  elif ($c | has("enabled")) and ($c.enabled | type) != "boolean" then "chat.enabled must be true or false"
  elif $c.llm == null or $c.llm == "none" then empty
  elif ($c.llm | type) != "object" then "chat.llm must be an object or \"none\""
  else $c.llm
    | if (.urls | type) != "array" or (.urls | length) == 0 or (.urls | all(link) | not) then "chat.llm.urls must list http(s) links"
      elif has("sha256") and ((.sha256 | type) != "array" or (.sha256 | all(hash) | not) or (.sha256 | length) != (.urls | length)) then "chat.llm.sha256 must list one hash per link"
      elif has("mmprojUrl") and (.mmprojUrl | link | not) then "chat.llm.mmprojUrl must be an http(s) link"
      elif has("mmprojSha256") and (.mmprojSha256 | hash | not) then "chat.llm.mmprojSha256 must be a sha256"
      elif has("ctx") and (.ctx | count | not) then "chat.llm.ctx must be a whole number of 1 or more"
      elif has("parallel") and (.parallel | count | not) then "chat.llm.parallel must be a whole number of 1 or more"
      elif has("args") and (.args | line | not) then "chat.llm.args must be text on one line"
      else empty end
  end'

_llm_settle() {
    local config="$WORKSPACE/config.json" problem file name value
    if ! jq -e 'type == "object"' "$config" >/dev/null 2>&1; then
        say "$config is not valid JSON: fix it (or what CONFIG_URL points at) and start again."
        return 1
    fi
    if ! problem=$(jq -r "$_llm_check" "$config") || [[ -n "$problem" ]]; then
        say "the config's chat settings cannot be used: ${problem:-unreadable}."
        return 1
    fi
    [[ "$(jq -r '.chat.enabled' "$config")" == false ]] && _llm_set CHAT off
    _llm_set CHAT on
    [[ "$CHAT" == on ]] || return 0

    if [[ -n "${LLM_URL:-}" ]]; then
        [[ "$(jq -r '.chat | has("llm")' "$config" 2>/dev/null)" == true ]] \
            && say "LLM_URL is set on the pod: it is used in place of the config's chat model"
        return 0
    fi
    case "$(jq -r '.chat.llm | type' "$config")" in
        string)
            _llm_set LLM_URL none ;;
        object)
            say "the chat's LLM comes from the config"
            while IFS=$'\t' read -r name value; do
                _llm_set "$name" "$value"
            done < <(jq -r '.chat.llm | {
                    LLM_URL: (.urls | join(" ")), LLM_SHA256: ((.sha256 // []) | join(" ")),
                    MMPROJ_URL: .mmprojUrl, MMPROJ_SHA256: .mmprojSha256,
                    LLM_CTX: .ctx, LLM_PARALLEL: .parallel, LLM_EXTRA_ARGS: .args
                } | to_entries[] | select(.value != null) | "\(.key)\t\(.value)"' "$config") ;;
        *)
            file=$(jq -r '.template_default as $id | .presets[] | select(.id == $id) | .file' "$_llm_preset_dir/index.json")
            say "the chat's LLM is the image's own (${file%.env})"
            while IFS= read -r value; do
                [[ "$value" =~ ^[A-Z_0-9]+= ]] && _llm_set "${value%%=*}" "${value#*=}"
            done < "$_llm_preset_dir/$file" ;;
    esac
    [[ -n "${LLM_URL:-}" ]] || { say "no chat model found in the config or in the image."; return 1; }
}

_llm_settle
