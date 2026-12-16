#!/bin/sh
export JAVA_HOME=/usr/lib/jvm/java-25-openjdk
export HORIZON_LAUNCHER_NO_SELF_UPDATE=1 HORIZON_LAUNCHER_DESKTOP_EXEC=/usr/bin/horizonmc
exec /usr/lib/horizon/launcher "$@"
