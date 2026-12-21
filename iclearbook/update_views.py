"""업데이트 화면: GitHub 에서 새 버전을 받아 덮어쓴다 (이 PC에서만 열림)."""
from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for

from . import browser as br
from . import selfupdate as su

bp = Blueprint("upd", __name__, url_prefix="/update")


@bp.route("/", methods=["GET", "POST"])
def page():
    conf = su.load_conf(current_app.config.get("UPDATE_ROOT"))
    if request.method == "POST":
        token = request.form.get("token", "").strip()
        if request.form.get("token_clear"):
            conf["token"] = ""
        elif token:
            conf["token"] = token
        conf["branch"] = request.form.get("branch", "").strip() or su.DEFAULT_BRANCH
        su.save_conf(conf, current_app.config.get("UPDATE_ROOT"))
        flash("업데이트 설정을 저장했습니다.")
        return redirect(url_for("upd.page", check=1))
    info, err = None, ""
    if request.args.get("check"):
        try:
            info = su.check(conf)
            su.LATEST.clear()
            su.LATEST.update(info)
        except su.UpdateError as exc:
            err = str(exc)
    root = current_app.config.get("UPDATE_ROOT")
    return render_template("update.html", conf=conf, info=info, err=err, has_token=bool(conf["token"]),
                           wl_tab="update", browsers=br.installed(), browser=br.load(root))


@bp.route("/browser", methods=["POST"])
def browser():
    key = request.form.get("browser", "")
    if key in dict(br.CHOICES):
        br.save(key, current_app.config.get("UPDATE_ROOT"))
        flash(f"다음에 켤 때부터 {br.label(key)}(으)로 엽니다.")
    return redirect(url_for("upd.page"))


@bp.route("/run", methods=["POST"])
def run():
    root = current_app.config.get("UPDATE_ROOT")
    try:
        skip = su.SERVER_SKIP if current_app.config.get("WORKLOG_ONLY") else su.ADMIN_SKIP
        res = su.update(current_app.config["DATABASE"], conf=su.load_conf(root), root=root, skip=skip)
    except su.UpdateError as exc:
        flash(str(exc), "error")
        return redirect(url_for("upd.page"))
    except Exception as exc:  # 백업 실패 등
        flash(f"업데이트하지 못했습니다: {exc}", "error")
        return redirect(url_for("upd.page"))
    su.LATEST.clear()
    restarting = False
    if res.get("changed") and not current_app.testing:
        restarting = su.restart_later(bool(current_app.config.get("WORKLOG_ONLY")), root=root)
    return render_template("update_done.html", res=res, wl_tab="update", restarting=restarting)
