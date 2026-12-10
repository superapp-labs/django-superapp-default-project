#!/bin/bash

set -e

# pip 25.1+ rejects extras in an #egg= fragment ("git+https://...#egg=name[extra]"), and the Python 3.13 images ship
# a newer pip. Rewrite such lines to the direct reference form pip accepts ("name[extra] @ git+https://..."), so apps
# whose requirements.txt still uses the old form keep installing.
{
  cat requirements.txt
  echo ""

  find . -name "requirements.txt" -print0 | xargs -0 -I {} sh -c 'cat {}; echo ""'
} | sed -E 's|^[[:space:]]*([a-z]+\+[^#[:space:]]+)#egg=([A-Za-z0-9_.-]+(\[[^]]*\])?)[[:space:]]*$|\2 @ \1|'
