#!/bin/sh
# npm puts the .bin folder of every parent directory in front of PATH. A stray "node" up there would replace
# the version npm itself runs on, so put that one back first.
PATH="$(dirname "$npm_node_execpath"):$PATH" exec "$@"
