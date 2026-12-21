import os
import warnings

from flask import Flask

from . import db

# 작업일지의 '데이터 유효성 검사' 확장 기능은 읽을 필요가 없어 경고를 숨긴다.
warnings.filterwarnings("ignore", message="Data Validation extension", module="openpyxl")

CATEGORIES = ["인쇄", "재단", "유니폼", "부속", "기타"]
UNITS = ["야드", "미터", "장", "벌", "개"]


def create_app(test_config=None):
    app = Flask(__name__)
    data_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
    app.config.update(
        SECRET_KEY="local-only",  # PC 안에서만 쓰는 프로그램
        DATABASE=os.path.join(data_dir, "iclearbook.db"),
        MAX_CONTENT_LENGTH=50 * 1024 * 1024,
        TEMPLATES_AUTO_RELOAD=True,  # 화면(html) 수정이 새로고침만으로 반영되게
    )
    if test_config:
        app.config.update(test_config)
    os.makedirs(os.path.dirname(app.config["DATABASE"]), exist_ok=True)
    db.init_db(app.config["DATABASE"])
    app.teardown_appcontext(db.close_db)
    app.jinja_env.globals.update(CATEGORIES=CATEGORIES, UNITS=UNITS)

    @app.template_filter("won")
    def won(value):
        return f"{int(round(value or 0)):,}"

    @app.template_filter("qty")
    def qty(value):
        if value is None:
            return ""
        return f"{value:g}"

    from .views import bp, sidebar_context
    app.register_blueprint(bp)
    from .erp import bp as erp_bp
    app.register_blueprint(erp_bp)
    from .daily import bp as daily_bp
    app.register_blueprint(daily_bp)
    from .groupware import bp as gw_bp, log_access
    app.register_blueprint(gw_bp)
    from .hr import bp as hr_bp
    app.register_blueprint(hr_bp)
    from . import shipping  # noqa: F401  거래처 연락처·택배 이력 라우트를 작업일지 블루프린트에 붙인다
    from .work_views import admin as wl_bp, bp as work_bp, guard, guard_worklog
    app.register_blueprint(work_bp)
    app.register_blueprint(wl_bp)
    from .update_views import bp as upd_bp
    app.register_blueprint(upd_bp)
    wl_only = bool(app.config.get("WORKLOG_ONLY"))
    # 다른 PC(직원)에서 접속하면 작업일지 화면만 열린다. 작업일지 전용(서버 PC)이면 장부·ERP 화면은 아예 없음
    app.before_request(guard_worklog if wl_only else guard)
    if not wl_only:
        app.before_request(log_access)  # 저장·삭제와 다른 PC 접속을 접근 기록에 남김 (기능을 켰을 때만)
    app.context_processor(sidebar_context)
    from .selfupdate import LATEST
    app.context_processor(lambda: {"wl_only": wl_only, "wl_layout": "work_base.html" if wl_only else "base.html",
                                   "update_new": bool(LATEST.get("new"))})
    return app
