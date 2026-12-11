if command -v mise >/dev/null 2>&1; then
    eval "$(mise activate zsh)"
fi

# Ghostty injects its shell integration (the `ssh` wrapper among it) only into the shell it
# starts; a shell replaced with `exec zsh` (reload, machine update, bash handoff) keeps
# TERM=xterm-ghostty but loses it, so ssh would send a TERM that most hosts do not know.
# Source it again; it skips itself when it is already active.
if [[ $TERM == xterm-ghostty && -r ${GHOSTTY_RESOURCES_DIR:-}/shell-integration/zsh/ghostty-integration ]]; then
    builtin source "$GHOSTTY_RESOURCES_DIR/shell-integration/zsh/ghostty-integration"
fi
