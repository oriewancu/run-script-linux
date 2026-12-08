#!/bin/bash

# Generate UUID
uuid=$(python3 -c "import uuid; print(uuid.uuid4())" 2>/dev/null || uuidgen)

# Copy to clipboard (supports Wayland, X11/xclip, and xsel)
if [ -n "$WAYLAND_DISPLAY" ] && command -v wl-copy &>/dev/null; then
    echo -n "$uuid" | wl-copy
elif command -v xclip &>/dev/null; then
    echo -n "$uuid" | xclip -selection clipboard 2>/dev/null
elif command -v xsel &>/dev/null; then
    echo -n "$uuid" | xsel --clipboard --input 2>/dev/null
fi

