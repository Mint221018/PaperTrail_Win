#!/usr/bin/env bash
# Managed local search node, also usable from the command line. Keep its index in a dedicated Docker volume.
set -euo pipefail
papertrail_opensearch_image="${PAPERTRAIL_OPENSEARCH_IMAGE:-opensearchproject/opensearch:3.9.0}"

if command -v docker >/dev/null 2>&1; then
    papertrail_docker="$(command -v docker)"
elif [[ -x /Applications/Docker.app/Contents/Resources/bin/docker ]]; then
    papertrail_docker=/Applications/Docker.app/Contents/Resources/bin/docker
else
    echo '未找到Docker命令，请安装并启动Docker Desktop或配置本机Docker。' >&2
    exit 1
fi

case "${1:-}" in
  start)
    # From the backend, Docker itself may still be starting on a fresh login.
    # Docker Desktop is optional. Keep the HTTP application available meanwhile.
    if [[ "${2:-}" == --background ]] && [[ "$(uname -s)" == Darwin ]] \
        && [[ -d /Applications/Docker.app ]] && ! "$papertrail_docker" info >/dev/null 2>&1; then
      open -gj -a Docker
      for ((attempt=0;attempt<45;attempt++)); do
        if "$papertrail_docker" info >/dev/null 2>&1; then break; fi
        sleep 1
      done
    fi
    if ! "$papertrail_docker" info >/dev/null; then
      echo 'Docker尚未运行，PaperTrail将继续使用SQLite。' >&2
      exit 1
    fi
    if "$papertrail_docker" container inspect papertrail-search >/dev/null 2>&1; then
      "$papertrail_docker" start papertrail-search
    else
      "$papertrail_docker" run -d --name papertrail-search --cpus=2 --memory=4g \
        -p 127.0.0.1:19200:9200 -v papertrail-search:/usr/share/opensearch/data \
        -e discovery.type=single-node -e DISABLE_SECURITY_PLUGIN=true \
        -e 'OPENSEARCH_JAVA_OPTS=-Xms1536m -Xmx1536m' \
        "$papertrail_opensearch_image"
    fi
    echo '等待节点可用：http://127.0.0.1:19200'
    for ((attempt=0;attempt<60;attempt++)); do
      if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:19200/ >/dev/null 2>&1; then
        echo 'OpenSearch已就绪'
        exit 0
      fi
      sleep 1
    done
    echo 'OpenSearch尚未就绪，请检查Docker中的papertrail-search日志。' >&2
    exit 1
    ;;
  stop) "$papertrail_docker" stop papertrail-search ;;
  *) echo "用法：bash scripts/opensearch-local.sh start|stop" >&2; exit 2 ;;
esac
