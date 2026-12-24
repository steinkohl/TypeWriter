#!/bin/sh
# Local language model for the conversation mode (typewriterd --chat):
# installs Ollama (official installer) and downloads the model.
#   sudo ./install-llm.sh [model]      default: gemma4:e2b-it-qat
set -e
MODEL="${1:-gemma4:e2b-it-qat}"
if ! command -v ollama >/dev/null 2>&1; then
	curl -fsSL https://ollama.com/install.sh | sh
fi
systemctl enable --now ollama >/dev/null 2>&1 || true
ollama pull "$MODEL"

# switch the conversation mode on (typewriterd starts with the Pi)
CONF=/etc/default/typewriterd
if [ -e "$CONF" ] && ! grep -q -- "--chat" "$CONF"; then
	sed -i "s/^TYPEWRITERD_OPTS=\"\(.*\)\"/TYPEWRITERD_OPTS=\"\1 --chat --chat-model $MODEL\"/" "$CONF"
	echo "Added --chat --chat-model $MODEL to $CONF"
fi
systemctl restart typewriterd 2>/dev/null || true
echo
echo "Model $MODEL is ready. On the typewriter, Code + A starts a conversation in German, Code + S in English, Code + F the question desk; Code + Q ends it."
