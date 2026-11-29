#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

mkdir -p target/classes target/lib
stage=$(mktemp -d target/.build.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
repo=https://repo.maven.apache.org/maven2/com/fasterxml/jackson/core

fetch_jar() {
    local artifact=$1 version=$2 digest=$3
    local filename="$artifact-$version.jar"
    local jar="target/lib/$filename"
    local partial="$stage/$filename.part"
    if [[ -f $jar ]] && printf '%s  %s\n' "$digest" "$jar" | sha256sum --check --status; then
        return
    fi
    curl -fsSL --retry 2 --max-time 90 "$repo/$artifact/$version/$filename" -o "$partial"
    printf '%s  %s\n' "$digest" "$partial" | sha256sum --check --status
    mv -- "$partial" "$jar"
}

fetch_jar jackson-databind 2.21.9 ab80cc1fca4635a0bfc2406b0abe147cf2407f94fbba9d2d1e04827c96721904
fetch_jar jackson-core 2.21.9 755ce7fe06e54a8d61ce52f91d39324da17a854ff8debbb0c553912a8c304a00
fetch_jar jackson-annotations 2.21 53ca085f4a150f703f49e1aabd935bd03b43e1ea3d55d135438292af22cef56b

mkdir "$stage/classes"
javac --release 17 -encoding UTF-8 -cp 'target/lib/*' -d "$stage/classes" \
    src/main/java/bridge/rpc/*.java

# Keep the public classpath readable while another build or JVM uses it.
shopt -s globstar
for compiled in "$stage"/classes/**/*.class; do
    dest="target/classes/${compiled#"$stage/classes/"}"
    mkdir -p -- "${dest%/*}"
    mv -T -- "$compiled" "$dest"
done
