#!/usr/bin/env bash
# Zeus 全量测试一键运行脚本
# 用法: ./run_tests.sh [layer]   （默认全量：test/ 全量 + e2e/）
# 可选 layer: unit | contract | matrix | concurrency | e2e | all
set -e
cd "$(dirname "$0")"
PY=./.venv/Scripts/python.exe
[ -x "$PY" ] || PY=python

run() {
  echo "──────────────────────────────────────────────"
  echo "▶ $1"
  echo "──────────────────────────────────────────────"
  shift
  "$PY" -m pytest "$@" -q --tb=short
}

LAYER="${1:-all}"

case "$LAYER" in
  unit)        run "L0 单元/回归测试" test/services/test_regression_fixes.py ;;
  contract)    run "L1 契约自动化（OpenAPI vs api.js）" test/services/test_api_contract.py ;;
  matrix)      run "L2 权限矩阵 + 设置/上传/任务生命周期" test/services/test_permission_matrix.py test/services/test_settings_upload_task.py ;;
  concurrency) run "L4 并发与配置隔离" test/services/test_concurrency.py ;;
  e2e)         run "L3 GUI E2E（Playwright 无头）" e2e/test_e2e.py ;;
  all)
    # 全量收集 test/ 下全部 44 个模块 + e2e，杜绝"只跑 6 个模块的假绿"。
    run "L0-L2+L4 全量 pytest（test/ 全部模块）" test/
    run "L3 GUI E2E（Playwright 无头）" e2e/
    ;;
  *)
    echo "未知层: $LAYER（可选: unit/contract/matrix/concurrency/e2e/all）"
    exit 1
    ;;
esac

echo ""
echo "✅ 全部通过：$LAYER"
