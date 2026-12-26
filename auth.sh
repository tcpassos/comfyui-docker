# shellcheck shell=bash
# =============================================================================
#  comfy-auth — what opens ComfyUI's public port. Sourced, not run: by entrypoint.sh,
#  before anything is downloaded, so a bad value fails fast. Source comfy-storage
#  before it (WORKSPACE). Returns 1, after saying why, when a value cannot be used.
#
#  ComfyUI runs code for whoever reaches it (custom nodes, ComfyUI-Manager), so the
#  public port asks for a token by default; see /etc/nginx/comfyui.conf.template.
#    COMFYUI_AUTH_MODE       token (default) or off: whoever has the address can use it.
#    COMFYUI_TOKEN           The token (a Runpod secret, for one you know ahead), else
#                            Vast.ai's OPEN_BUTTON_TOKEN, when its Open button opens
#                            ComfyUI (OPEN_BUTTON_PORT) and not another port, else
#                            one generated on the first boot and kept on the volume.
#    COMFYUI_LOGIN_PASSWORD  A password for the sign-in page, of any characters, when the
#                            token is the generated one. Only that page takes it: the
#                            cookie it sets is always the token, never the password.
#    COMFYUI_LOGIN_HINT      What the sign-in page tells the person to type, in plain
#                            text, when the token is the generated one. Anyone who opens
#                            the page reads it.
#  The last two are kept in shell variables, out of the environment of everything the
#  caller starts.
#
#  Sets, for nginx's config and the log: COMFY_AUTH_MODE, COMFY_AUTH_DEFAULT, COMFY_TOKEN,
#  COMFY_TOKEN_FROM, COMFY_TOKEN_FILE, COMFY_PASSWORD, COMFY_PASSWORD_FROM; for the
#  sign-in page: COMFY_PAGE_LABEL, COMFY_PAGE_ENCODE and the function comfy_login_page.
# =============================================================================

_auth_say() { printf '\e[36m[auth]\e[0m %s\n' "$*"; }

_auth_new_token() { python3 -c "import secrets; print(secrets.token_urlsafe(32))"; }

# The token is written into nginx's config: only URL-safe characters, and long enough.
_auth_valid_token() { [[ "$1" =~ ^[A-Za-z0-9_-]{20,}$ ]]; }

# The password as base64url of its UTF-8 (trimmed, NFC, without "="), so any character
# is safe in nginx's config; the sign-in page encodes what is typed the same way.
# Prints nothing when the password is not valid UTF-8.
_auth_encode() {
    AUTH_TEXT="$1" python3 -c 'import base64, os, unicodedata
p = unicodedata.normalize("NFC", os.environ["AUTH_TEXT"].strip())
print(base64.urlsafe_b64encode(p.encode()).decode().rstrip("="))' 2>/dev/null
}

_auth_settle() {
    local password="${COMFYUI_LOGIN_PASSWORD:-}" hint="${COMFYUI_LOGIN_HINT:-}" encoded
    local port="${COMFYUI_PORT:-8188}"
    unset COMFYUI_LOGIN_PASSWORD COMFYUI_LOGIN_HINT
    COMFY_AUTH_MODE="${COMFYUI_AUTH_MODE:-token}"
    COMFY_TOKEN_FILE="${WORKSPACE}/.comfyui-token"
    COMFY_TOKEN="" COMFY_TOKEN_FROM="" COMFY_PASSWORD="" COMFY_PASSWORD_FROM=""
    COMFY_PAGE_ENCODE=plain
    COMFY_PAGE_LABEL="Type the token from the pod's log (the line 'ComfyUI: open …?token=…'), or open that link"

    case "$COMFY_AUTH_MODE" in
        token) COMFY_AUTH_DEFAULT=deny ;;
        off)
            # Nothing matches these: they are never shown or kept.
            COMFY_AUTH_DEFAULT=allow
            COMFY_TOKEN=$(_auth_new_token) COMFY_PASSWORD=$(_auth_new_token)
            _auth_say "========================================================="
            _auth_say " COMFYUI_AUTH_MODE=off: ComfyUI has NO token. Whoever has"
            _auth_say " this pod's address can use it and run code on the pod."
            _auth_say "========================================================="
            return 0 ;;
        *)
            _auth_say "COMFYUI_AUTH_MODE must be 'token' (default) or 'off', not '${COMFY_AUTH_MODE}'"
            return 1 ;;
    esac

    if [[ -n "${COMFYUI_TOKEN:-}" ]]; then
        if [[ "$COMFYUI_TOKEN" == *"{{"* ]]; then
            _auth_say "COMFYUI_TOKEN is '${COMFYUI_TOKEN}': Runpod did not find that secret."
            _auth_say "Create the secret under Runpod > Secrets with that name, or fix the name."
            return 1
        elif ! _auth_valid_token "$COMFYUI_TOKEN"; then
            _auth_say "COMFYUI_TOKEN must be at least 20 characters of A-Z a-z 0-9 _ - only,"
            _auth_say "e.g. python3 -c 'import secrets; print(secrets.token_urlsafe(32))'."
            return 1
        fi
        COMFY_TOKEN="$COMFYUI_TOKEN" COMFY_TOKEN_FROM=COMFYUI_TOKEN
        COMFY_PAGE_LABEL="Type the pod's COMFYUI_TOKEN (Runpod: Edit Pod, Environment Variables; or the secret it names)"
    elif [[ -n "${OPEN_BUTTON_TOKEN:-}" && "${OPEN_BUTTON_PORT:-$port}" == "$port" ]]; then
        if _auth_valid_token "$OPEN_BUTTON_TOKEN"; then
            COMFY_TOKEN="$OPEN_BUTTON_TOKEN" COMFY_TOKEN_FROM=OPEN_BUTTON_TOKEN
            COMFY_PAGE_LABEL="Use Vast.ai's Open button, or type the instance's OPEN_BUTTON_TOKEN"
        else
            _auth_say "OPEN_BUTTON_TOKEN is too short or has other characters than"
            _auth_say "A-Z a-z 0-9 _ - (20 or more): not used for ComfyUI, which gets"
            _auth_say "a token of its own. Vast's Open button will show the sign-in page."
        fi
    fi
    if [[ -n "$COMFY_TOKEN" ]]; then
        COMFY_PASSWORD="$COMFY_TOKEN" COMFY_PASSWORD_FROM="$COMFY_TOKEN_FROM"
        _auth_say "ComfyUI's port asks for a token (from ${COMFY_TOKEN_FROM})"
        return 0
    fi

    # A token of the pod's own, kept on the volume.
    if [[ ! -s "$COMFY_TOKEN_FILE" ]]; then
        ( umask 077; _auth_new_token > "$COMFY_TOKEN_FILE" ) \
            || { _auth_say "Could not write $COMFY_TOKEN_FILE"; return 1; }
    fi
    COMFY_TOKEN=$(tr -d '[:space:]' < "$COMFY_TOKEN_FILE")
    if ! _auth_valid_token "$COMFY_TOKEN"; then
        _auth_say "$COMFY_TOKEN_FILE does not hold a valid token. Delete it to get a new one."
        return 1
    fi
    COMFY_TOKEN_FROM="$COMFY_TOKEN_FILE"
    COMFY_PASSWORD="$COMFY_TOKEN" COMFY_PASSWORD_FROM="$COMFY_TOKEN_FROM"
    _auth_say "ComfyUI's port asks for a token (from ${COMFY_TOKEN_FROM})"

    # The sign-in page's own password. The messages never carry it.
    if [[ -n "${password//[[:space:]]/}" ]]; then
        if [[ "$password" == *"{{"* ]]; then
            _auth_say "COMFYUI_LOGIN_PASSWORD names a Runpod secret that was not found."
            _auth_say "Create the secret under Runpod > Secrets, or fix the name."
            return 1
        fi
        encoded=$(_auth_encode "$password")
        if [[ ! "$encoded" =~ ^[A-Za-z0-9_-]+$ ]]; then
            _auth_say "COMFYUI_LOGIN_PASSWORD could not be read: the sign-in page takes the token"
            COMFY_PAGE_LABEL="The password set for this page does not open ComfyUI on this pod: the pod could not read it. Open the link in the pod's Logs (the line 'ComfyUI: open …?token=…'), or type the token from it"
            return 0
        elif (( ${#encoded} > 4000 )); then   # nginx refuses a word over 4 KB in its config
            _auth_say "COMFYUI_LOGIN_PASSWORD is too long: use one of up to 3,000 bytes."
            return 1
        fi
        # 12 UTF-8 bytes are 16 characters of base64url.
        if (( ${#encoded} < 16 )); then
            _auth_say "The sign-in page's password is short (under 12 bytes). The page allows"
            _auth_say "10 tries a minute; a longer password is safer."
        fi
        COMFY_PASSWORD="$encoded" COMFY_PASSWORD_FROM=COMFYUI_LOGIN_PASSWORD
        COMFY_PAGE_ENCODE=password
        COMFY_PAGE_LABEL="Type this pod's password for ComfyUI (COMFYUI_LOGIN_PASSWORD in the pod's settings)"
    fi
    [[ -n "${hint//[[:space:]]/}" ]] && COMFY_PAGE_LABEL="$hint"
    return 0
}

# comfy_login_page <template> <page>: the sign-in page, with what to type on this pod.
# Fixed text or the hint, never the token.
comfy_login_page() {
    local page label="$COMFY_PAGE_LABEL"
    page=$(< "$1") && [[ -n "$page" ]] || return 1
    # Quoted replacements: a bare "&" in one means the matched text, from bash 5.2 on.
    label=${label//'&'/'&amp;'}
    label=${label//'<'/'&lt;'}
    label=${label//'>'/'&gt;'}
    page=${page//__ENCODE__/"$COMFY_PAGE_ENCODE"}
    page=${page//__HINT__/"$label"}
    printf '%s\n' "$page" > "$2.tmp" && chmod 644 "$2.tmp" && mv -f "$2.tmp" "$2"
}

_auth_settle || return 1
