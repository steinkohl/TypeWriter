#!/bin/sh
# Local language model for the conversation mode (typewriterd --chat):
# installs Ollama (official installer) and downloads the model.
#   sudo ./install-llm.sh [model]      default: gemma3:4b
set -e
MODEL="${1:-gemma3:4b}"
if ! command -v ollama >/dev/null 2>&1; then
	curl -fsSL https://ollama.com/install.sh | sh
fi
systemctl enable --now ollama >/dev/null 2>&1 || true
ollama pull "$MODEL"
echo
echo "Model $MODEL is ready. Switch the conversation mode on in /etc/default/typewriterd:"
echo "  TYPEWRITERD_OPTS=\"--chat --chat-model $MODEL\""
echo "then: sudo systemctl restart typewriterd"
