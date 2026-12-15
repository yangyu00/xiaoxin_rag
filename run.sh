#!/usr/bin/env bash
# 用挂载整个项目的方式运行 xiaoxin_rag 容器。
# 默认后台（DETACH=1）拉起 FastAPI 查询服务，不占用当前终端；
# 显式 DETACH=0 可回到前台；详细用法见 how_to_run.txt（0~8 节）。
#
# 运行时机制五件套（变量 → DOCKER_ARGS 公共段落位 → 启动回显 → 目的与冲突 → 文档与验证）：
#   --user / --security-opt / -v / -w / -e TZ / -p 一律放在公共段，
#   后台、前台、一次性任务（smoke/verify/shell）都生效；how_to_run.txt 第 4/5/8 节
#   给出对应说明、绕过 run.sh 的等价命令与 Q&A 验证方式。
set -euo pipefail

IMAGE="${IMAGE:-xiaoxin_rag:latest}"
CONTAINER_NAME="${CONTAINER_NAME:-xiaoxin_rag}"
# run.sh 放在项目根（与 app/、requirements.txt、.env.example 同级）即可直接用；
# 放在别处时用 PROJECT_ROOT 显式指向项目根，挂载的仍是整个项目目录。
PROJECT_ROOT="${PROJECT_ROOT:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)}"
HOST_UID="$(id -u)"
HOST_GID="$(id -g)"
# seccomp：默认放开系统调用过滤（隔离强度低于 daemon 默认 profile）；
# SECCOMP_OPT=0 关闭（不加 --security-opt）；SECCOMP_OPT=<值> 换自定义 profile。
# 仅运行时参数，不写进镜像 config。
SECCOMP_OPT="${SECCOMP_OPT:-unconfined}"
# 日志落在挂载卷里，容器删掉也还在
LOG_FILE="${XIAOXIN_RUN_LOG:-${PROJECT_ROOT}/output/run.log}"
RUN_LOG_MAX_BYTES="${RUN_LOG_MAX_BYTES:-20971520}"   # 20 MiB
DOCKER_LOG_LIMIT="${DOCKER_LOG_LIMIT:-1}"
DOCKER_LOG_MAX_SIZE="${DOCKER_LOG_MAX_SIZE:-10m}"
DOCKER_LOG_MAX_FILE="${DOCKER_LOG_MAX_FILE:-3}"
RESTART_POLICY="${RESTART_POLICY:-unless-stopped}"
STARTUP_CHECK_SECONDS="${STARTUP_CHECK_SECONDS:-3}"
# 标准 build 镜像用 python3；自包含离线 tar 是 scratch 型，PATH 里没有 python3，
# tag 带 :offline 时自动切到镜像内 Python 绝对路径，也可用 PYTHON_BIN 显式覆盖。
PYTHON_BIN="${PYTHON_BIN:-python3}"
if [[ "$PYTHON_BIN" == "python3" && "$IMAGE" == *":offline" ]]; then
    PYTHON_BIN="/opt/yb/runtimes/python/3.12/bin/python3.12"
fi
SHELL_BIN="${SHELL_BIN:-/bin/sh}"
ENV_FILE="${ENV_FILE:-}"
HEALTH_CMD="${HEALTH_CMD:-}"
TZ_VALUE="${TZ:-Asia/Shanghai}"

if ! [[ "$STARTUP_CHECK_SECONDS" =~ ^[0-9]+$ ]]; then
    echo "错误: STARTUP_CHECK_SECONDS 只能是非负整数，当前值 '$STARTUP_CHECK_SECONDS'" >&2
    exit 2
fi

# 默认后台运行，不占终端。显式传 DETACH=0 可临时回前台看实时日志。
if [[ -n "${DETACH:-}" ]]; then DETACH_EXPLICIT=1; else DETACH_EXPLICIT=0; fi
DETACH="${DETACH:-1}"
if [[ "$DETACH" != "0" && "$DETACH" != "1" ]]; then
    echo "错误: DETACH 只能是 0（前台）或 1（后台），当前值 '$DETACH'" >&2
    exit 2
fi

# seccomp 落位：值 → 公共段参数 + 实际生效值回显
if [[ "$SECCOMP_OPT" == "0" ]]; then
    SECCOMP_ARGS=()
    SECCOMP_EFFECTIVE="关闭（不加 --security-opt，回落到 daemon 默认 profile）"
elif [[ "$SECCOMP_OPT" == *"="* ]]; then
    SECCOMP_ARGS=(--security-opt "$SECCOMP_OPT")
    SECCOMP_EFFECTIVE="$SECCOMP_OPT （自定义 profile，隔离强度以 profile 内容为准）"
else
    SECCOMP_ARGS=(--security-opt "seccomp=$SECCOMP_OPT")
    SECCOMP_EFFECTIVE="seccomp=$SECCOMP_OPT （放开系统调用过滤，隔离强度低于默认 profile）"
fi

# 端口优先级：命令行 XIAOXIN_PORT / PORT > 项目 .env > 默认 33333。
# 同一个解析值同时用于 -p 映射与 uvicorn --port，映射与监听不会错配。
resolve_server_port() {
    if [[ -n "${XIAOXIN_PORT:-}" ]]; then printf '%s' "$XIAOXIN_PORT"; return; fi
    if [[ -n "${PORT:-}" ]]; then printf '%s' "$PORT"; return; fi
    local env_file="$PROJECT_ROOT/.env" value=""
    if [[ -f "$env_file" ]]; then
        value="$(sed -n 's/^[[:space:]]*\(export[[:space:]]\+\)\?XIAOXIN_PORT[[:space:]]*=[[:space:]]*//p' "$env_file" | tail -n 1)"
        value="${value%%#*}"; value="${value//\"/}"; value="${value//\'/}"
        value="$(printf '%s' "$value" | tr -d '[:space:]')"
        if [[ -n "$value" ]]; then printf '%s' "$value"; return; fi
    fi
    printf '33333'
}

PORT_VALUE="$(resolve_server_port)"
if ! [[ "$PORT_VALUE" =~ ^[0-9]+$ ]]; then
    echo "错误: server 端口非法 '$PORT_VALUE'（应为 1~65535 的整数）" >&2; exit 2
fi
PORT_NUM=$((10#$PORT_VALUE))
if (( PORT_NUM < 1 || PORT_NUM > 65535 )); then
    echo "错误: server 端口非法 '$PORT_VALUE'（应为 1~65535 的整数）" >&2; exit 2
fi

# 把容器 stdout/stderr 追加到挂载卷里的持久文件（带时间戳，含 stdout + stderr）
archive_logs() {
    mkdir -p "$(dirname -- "$LOG_FILE")" 2>/dev/null || {
        echo "警告: 无法创建日志目录 $(dirname -- "$LOG_FILE")" >&2; return 0; }
    {
        printf '\n===== %s  container=%s =====\n' "$(date '+%Y-%m-%d %H:%M:%S %z')" "$CONTAINER_NAME"
        docker logs --timestamps "$CONTAINER_NAME" 2>&1 || true
    } >> "$LOG_FILE" || echo "警告: 日志归档写入失败: $LOG_FILE" >&2
    trim_run_log
}

trim_run_log() {
    [[ -f "$LOG_FILE" ]] || return 0
    local size keep
    size="$(stat -c %s "$LOG_FILE" 2>/dev/null || printf '0')"
    if ! [[ "$size" =~ ^[0-9]+$ ]] || (( size <= RUN_LOG_MAX_BYTES )); then return 0; fi
    keep=$(( RUN_LOG_MAX_BYTES / 2 ))
    if tail -c "$keep" "$LOG_FILE" > "${LOG_FILE}.trim" 2>/dev/null \
        && mv -f "${LOG_FILE}.trim" "$LOG_FILE" 2>/dev/null; then
        echo "归档日志超过 ${RUN_LOG_MAX_BYTES} 字节，已保留最近 ${keep} 字节: $LOG_FILE" >&2
    else
        rm -f "${LOG_FILE}.trim" 2>/dev/null || true
    fi
}

# 同名残留容器：running 直接拒绝；exited 先归档日志再清理
prepare_name() {
    docker inspect "$CONTAINER_NAME" >/dev/null 2>&1 || return 0
    local state code
    state="$(docker inspect -f '{{.State.Status}}' "$CONTAINER_NAME" 2>/dev/null || echo unknown)"
    if [[ "$state" == "running" ]]; then
        echo "错误: 容器 $CONTAINER_NAME 正在运行；用 ./run.sh logs 看日志，或 ./run.sh stop 停止后重试" >&2
        exit 1
    fi
    code="$(docker inspect -f '{{.State.ExitCode}}' "$CONTAINER_NAME" 2>/dev/null || echo '?')"
    archive_logs
    echo "发现上次退出的容器（status=$state, exit=$code），日志已归档到 $LOG_FILE，清理后继续启动"
    docker rm -f "$CONTAINER_NAME" >/dev/null || true
}

usage() {
    cat <<'EOF'
用法: ./run.sh [模式] [参数]              （详见 how_to_run.txt 0~8 节）

  all                 默认：后台启动 FastAPI 查询服务（本项目无调度进程，等同 serve）
  serve|api           只启动查询 API（uvicorn app.main:app）
  smoke [key=value..] 接口冒烟测试（tools/smoke_test.py，参数透传，自动前台）
  verify [参数..]      查询后端真机验证（tools/verify_query_backend.py，参数透传，自动前台）
  shell               进入容器调试（默认 /bin/sh，自动前台）
  logs                跟踪容器日志（docker logs -f，不停止容器）
  stop                归档日志后停止并删除容器（释放容器名）
  help                显示本帮助

环境变量（全部模式与前后台均生效的公共段参数）：
  IMAGE=...                    镜像名，默认 xiaoxin_rag:latest；离线 tar 用 xiaoxin_rag:offline
  CONTAINER_NAME=...           容器名，默认 xiaoxin_rag（固定 --name）
  PROJECT_ROOT=...             项目根（挂载到 /app），默认 run.sh 所在目录
  HOST_UID / HOST_GID          由 id -u / id -g 自动取值；--user "${HOST_UID}:${HOST_GID}"
  SECCOMP_OPT=unconfined       --security-opt seccomp=<值>；0 = 关闭，自定义 profile 路径写 <值>
  XIAOXIN_PORT=33333           server 端口；PORT=... 为兼容别名（XIAOXIN_PORT 优先）
  TZ=Asia/Shanghai             公共段 -e TZ
  PYTHON_BIN=python3           镜像内 python；:offline 镜像自动切到绝对路径
  SHELL_BIN=/bin/sh            shell 模式的命令；离线 tar 无 /bin/sh 时可设为 python 路径
  ENV_FILE=...                 可选 --env-file，额外凭据不进镜像
  HEALTH_CMD=...               可选 --health-cmd，换端口时覆盖镜像内固定 33333 的探测
  DETACH=1                     后台运行（默认，docker run -d，不加 --rm）
  DETACH=0                     前台运行（占用终端，实时日志，--rm -i [-t]）
  STARTUP_CHECK_SECONDS=3      后台启动后的秒退检测等待秒数，0 = 关闭
  XIAOXIN_RUN_LOG=...          日志归档路径，默认 <项目根>/output/run.log
  RUN_LOG_MAX_BYTES=20971520   归档日志上限，超过后只保留最近一半
  RESTART_POLICY=unless-stopped 长驻容器退出后的重启策略（no = 关闭）
  DOCKER_LOG_LIMIT=1           1=限制容器 json-file 日志；非 json-file 驱动设 0
  DOCKER_LOG_MAX_SIZE=10m      容器单份日志上限
  DOCKER_LOG_MAX_FILE=3        容器日志保留份数

后台模式不使用 --rm：启动失败时容器与日志都会保留，可直接
  docker logs xiaoxin_rag / ./run.sh logs / less output/run.log
排查完用 ./run.sh stop 清理；下次直接 ./run.sh 会自动归档旧容器日志并重启。

示例:
  ./run.sh                              # 默认 all，后台：server(33333)
  DETACH=0 ./run.sh serve               # 前台复现启动错误，日志直接打终端
  XIAOXIN_PORT=8081 ./run.sh           # 换端口，映射与监听一致
  SECCOMP_OPT=0 ./run.sh                # 关闭 seccomp 放开
  SECCOMP_OPT=/etc/docker/seccomp.json ./run.sh   # 自定义 profile
  IMAGE=xiaoxin_rag:offline ./run.sh    # 用自包含离线 tar 镜像
  ./run.sh smoke --list                 # 列出冒烟测试场景
  ./run.sh logs                         # 看启动失败原因
  ./run.sh stop                         # 归档日志并清理，然后改 .env 重新 ./run.sh
EOF
}

MODE="${1:-all}"
if [[ $# -gt 0 ]]; then shift; fi

case "$MODE" in
    all|both|serve|api)
        CMD=("$PYTHON_BIN" -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT_VALUE")
        PORTS=(-p "${PORT_VALUE}:${PORT_VALUE}")
        ;;
    smoke)  CMD=("$PYTHON_BIN" tools/smoke_test.py "$@"); PORTS=() ;;
    verify) CMD=("$PYTHON_BIN" tools/verify_query_backend.py "$@"); PORTS=() ;;
    shell)  CMD=("$SHELL_BIN"); PORTS=() ;;
    logs)
        if ! docker inspect "$CONTAINER_NAME" >/dev/null 2>&1; then
            echo "容器 $CONTAINER_NAME 不存在（可能已被 --rm 清理）；持久日志见 $LOG_FILE" >&2
            exit 1
        fi
        echo "跟踪 $CONTAINER_NAME 日志（Ctrl+C 只退出跟踪，不会停容器）"
        exec docker logs -f "$CONTAINER_NAME"
        ;;
    stop|rm)
        if docker inspect "$CONTAINER_NAME" >/dev/null 2>&1; then
            archive_logs
            docker rm -f "$CONTAINER_NAME"
            echo "已停止并删除容器 $CONTAINER_NAME；日志归档: $LOG_FILE"
        else
            echo "容器 $CONTAINER_NAME 不存在（可能已被 --rm 清理）；持久日志见 $LOG_FILE"
        fi
        exit 0
        ;;
    help|-h|--help) usage; exit 0 ;;
    *) echo "错误: 未知模式 '$MODE'" >&2; usage >&2; exit 2 ;;
esac

# 未显式指定 DETACH 时，一次性任务与交互调试保持前台
if [[ "$DETACH_EXPLICIT" == "0" ]]; then
    case "$MODE" in smoke|verify|shell) DETACH=0 ;; esac
fi

prepare_name

# ---------- DOCKER_ARGS 公共段：后台 / 前台 / 一次性任务都生效 ----------
DOCKER_ARGS=(
    --name "$CONTAINER_NAME"
    --user "${HOST_UID}:${HOST_GID}"
    "${SECCOMP_ARGS[@]}"
    -v "${PROJECT_ROOT}:/app"
    -w /app
    -e PYTHONUNBUFFERED=1
    -e PYTHONDONTWRITEBYTECODE=1
    -e "TZ=${TZ_VALUE}"
    -e "XIAOXIN_PORT=${PORT_VALUE}"
    "${PORTS[@]}"
)
if [[ -n "$ENV_FILE" ]]; then DOCKER_ARGS+=(--env-file "$ENV_FILE"); fi
if [[ -n "$HEALTH_CMD" ]]; then DOCKER_ARGS+=(--health-cmd "$HEALTH_CMD"); fi

if [[ "$DETACH" == "1" ]]; then
    DOCKER_ARGS+=(-d)     # 不加 --rm：秒退时 Docker 会连 json-file 日志一起删掉
    case "$MODE" in
        all|both|serve|api)
            DOCKER_ARGS+=(--restart "$RESTART_POLICY")
            if [[ "$DOCKER_LOG_LIMIT" == "1" ]]; then
                DOCKER_ARGS+=(--log-opt "max-size=${DOCKER_LOG_MAX_SIZE}" --log-opt "max-file=${DOCKER_LOG_MAX_FILE}")
            fi
            ;;
    esac
else
    DOCKER_ARGS+=(--rm -i)
    if [[ -t 0 ]]; then DOCKER_ARGS+=(-t); fi
fi

# ---------- 启动回显（逐项与 DOCKER_ARGS 实际拼出的值一致） ----------
echo "模式 : $MODE"
echo "容器 : $CONTAINER_NAME"
echo "镜像 : $IMAGE"
echo "挂载 : ${PROJECT_ROOT} -> /app （整个项目）"
echo "用户 : ${HOST_UID}:${HOST_GID} （非 root，与当前终端一致）"
echo "seccomp : ${SECCOMP_EFFECTIVE}"
echo "时区 : ${TZ_VALUE} （-e TZ，公共段）"
echo "命令 : ${CMD[*]}"
if [[ ${#PORTS[@]} -gt 0 ]]; then echo "端口 : ${PORT_VALUE} -> ${PORT_VALUE} （XIAOXIN_PORT）"; fi
if [[ "$MODE" == "all" || "$MODE" == "both" || "$MODE" == "serve" || "$MODE" == "api" ]]; then
    echo "进程 : 单一 uvicorn 进程；lifespan 三路自检失败只记 warning，不阻断启动"
fi
if [[ "$DETACH" == "1" ]]; then
    echo "运行 : 后台（失败时保留容器与日志，不自动删除）"
else
    echo "运行 : 前台（DETACH=0，占用终端；Ctrl+C 联动停止子进程）"
fi

if [[ "$DETACH" == "1" ]]; then
    if ! CONTAINER_ID="$(docker run "${DOCKER_ARGS[@]}" "$IMAGE" "${CMD[@]}")"; then
        echo "错误: docker run 创建容器失败（镜像 $IMAGE 是否存在？端口 ${PORT_VALUE} 是否被占用？）" >&2
        exit 1
    fi
    echo "容器ID: $CONTAINER_ID"

    if [[ "$STARTUP_CHECK_SECONDS" != "0" ]]; then
        sleep "$STARTUP_CHECK_SECONDS"
        restarts="$(docker inspect -f '{{.RestartCount}}' "$CONTAINER_NAME" 2>/dev/null || echo 0)"
        if [[ "$restarts" =~ ^[0-9]+$ ]] && (( restarts > 0 )); then
            echo "警告: 容器已自动重启 ${restarts} 次（可能处于崩溃循环），请查 ./run.sh logs" >&2
        fi
        state="$(docker inspect -f '{{.State.Status}}' "$CONTAINER_NAME" 2>/dev/null || echo missing)"
        if [[ "$state" != "running" && "$state" != "missing" ]]; then
            code="$(docker inspect -f '{{.State.ExitCode}}' "$CONTAINER_NAME" 2>/dev/null || echo '?')"
            archive_logs
            echo "----- 启动日志（已归档到 $LOG_FILE）-----"
            docker logs "$CONTAINER_NAME" 2>&1 || true
            echo "------------------------------------------"
            if [[ "$code" != "0" ]]; then
                echo "启动失败（exit=$code），容器已保留为 $CONTAINER_NAME" >&2
                echo "排查: docker logs $CONTAINER_NAME | ./run.sh logs | less $LOG_FILE" >&2
                echo "清理: ./run.sh stop" >&2
                exit 1
            fi
            echo "容器已正常结束（exit=0），自动清理"
            docker rm -f "$CONTAINER_NAME" >/dev/null || true
            exit 0
        fi
    fi
    echo "看日志: docker logs -f $CONTAINER_NAME   （或 ./run.sh logs）"
    echo "日志归档: $LOG_FILE （stop 时写入，容器删除后仍可查）"
    echo "停服务: ./run.sh stop   （归档日志后删除容器，释放容器名）"
    exit 0
fi
exec docker run "${DOCKER_ARGS[@]}" "$IMAGE" "${CMD[@]}"
