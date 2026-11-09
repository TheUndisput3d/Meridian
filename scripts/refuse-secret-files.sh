#!/usr/bin/env sh
# Pre-commit guard: refuse to commit environment files, keys and OAuth credentials.
status=0
for f in "$@"; do
  case "$(basename "$f")" in
    .env.example) ;;
    .env|.env.*|*.pem|*.key|credentials*|client_secret*.json|token*.json)
      echo "refusing to commit secret-like file: $f" >&2
      status=1
      ;;
  esac
done
exit $status
