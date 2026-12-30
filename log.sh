# shellcheck shell=bash
# =============================================================================
#  comfy-log — the container's output, mirrored to a file. Sourced, not run: by
#  entrypoint.sh, as soon as it knows where the data folder is.
#
#  comfy_log_start <file>   from here on, everything the caller and its programs print
#                           goes to the container's own output and is added to <file>.
#                           fd 3 is that output alone, for what must not be kept.
#
#  The mirror is a tee that ends with the container, so on exit the caller waits for it to
#  write what is left: usually the very message that says why the start failed.
# =============================================================================

comfy_log_start() {
    exec 3>&1
    exec > >(exec tee -a "$1") 2>&1
    _log_tee=$!
    trap _log_finish EXIT
}

# tee ends when nobody holds its input any more: this shell lets go of it, and the
# programs it left in the background are stopped (the container is ending anyway). A
# program of a custom node may still hold it, hence the limit, under the 10 seconds that
# `docker stop` gives. The caller's exit status is kept.
# With an EXIT trap, bash also ends on a TERM that the caller does not handle; without one,
# PID 1 ignores it, and a container stopped while it installs took those 10 seconds.
_log_finish() {
    local jobs i
    trap '' INT TERM
    jobs=$(jobs -pr)
    exec >/dev/null 2>&1
    # shellcheck disable=SC2086  # one PID per word
    [[ -n "$jobs" ]] && kill -TERM $jobs
    # Not `timeout 5 tail --pid`: they inherit the ignored TERM, and some versions of
    # timeout then never end tail.
    for (( i = 0; i < 50; i++ )); do
        kill -0 "$_log_tee" || return 0
        sleep 0.1
    done
}
