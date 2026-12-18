#!/bin/sh

# UFlinux keeps NVIDIA's EGL dispatch separate from the system Mesa libraries.
if [ -d /sys/module/nvidia ] && [ -r /usr/lib/uflinux-nvidia/libEGL.so.1 ]; then
	export LD_LIBRARY_PATH=/usr/lib/uflinux-nvidia${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
fi

exec /usr/libexec/uflinux-rds-wolf.bin "$@"
