from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, Response
from flask_login import login_required, current_user
from functools import wraps
from app.models import User, Customer, Visit, Order, Attendance, Payment, RepLocation
from app import db
from app.timezone_utils import now_ist, today_ist
from datetime import datetime, date, timedelta
import csv
import io
import zipfile

admin_bp = Blueprint('admin', __name__)


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != 'admin':
            flash('Admin access required.', 'danger')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


@admin_bp.route('/dashboard')
@login_required
@admin_required
def dashboard():
    today = today_ist()
    timeframe = request.args.get('timeframe', 'today')

    week_start = today - timedelta(days=today.weekday())
    month_start = date(today.year, today.month, 1)

    # Base visit filters based on timeframe
    if timeframe == 'week':
        time_label = 'This Week'
        visit_date_filter = Visit.visit_date >= week_start
    elif timeframe == 'month':
        time_label = 'This Month'
        visit_date_filter = Visit.visit_date >= month_start
    elif timeframe == 'all':
        time_label = 'All Time'
        visit_date_filter = True
    else:
        timeframe = 'today'
        time_label = "Today's"
        visit_date_filter = Visit.visit_date == today

    total_reps = User.query.filter_by(role='rep', is_active=True).count()
    total_customers = Customer.query.filter_by(is_active=True).count()

    # Core 3 Insights
    # 1. Order Strike Rate (Visits with Order / Met Visits)
    scoped_visits = Visit.query.filter(visit_date_filter)
    total_scoped_visits = scoped_visits.count()
    total_met_visits = scoped_visits.filter(Visit.outcome == 'met').count()
    total_order_visits = scoped_visits.filter(Visit.has_order == True).count()
    team_strike_rate = round((total_order_visits / total_met_visits * 100), 1) if total_met_visits > 0 else 0.0

    # 2. Dual-Hit Index (Both Order + Payment in same visit)
    total_dual_hits = scoped_visits.filter(Visit.has_order == True, Visit.has_payment == True).count()

    # 3. Pure Debt Recovery Visits (Cash Rescue: Payment = Yes, Order = No)
    total_cash_rescues = scoped_visits.filter(Visit.has_payment == True, Visit.has_order == False).count()

    # General Attendance & Order Stats
    today_attendance = db.session.query(Attendance.rep_id).filter(
        Attendance.attendance_date == today,
        Attendance.day_start != None
    ).distinct().count()

    today_orders = Order.query.filter(Order.order_date == today, Order.status != 'no_order').count()
    today_collections = Payment.query.filter(Payment.collection_date == today).count()

    # Recent visits
    recent_visits = Visit.query.order_by(Visit.check_in_time.desc(), Visit.id.desc()).limit(10).all()

    # Rep Scorecard with Strike Rate, Dual-Hits & Cash Rescues
    reps = User.query.filter_by(role='rep', is_active=True).order_by(User.name).all()
    rep_activity = []
    for rep in reps:
        active_att = Attendance.query.filter_by(rep_id=rep.id, day_end=None).order_by(Attendance.id.desc()).first()
        latest_att = Attendance.query.filter_by(rep_id=rep.id, attendance_date=today).order_by(Attendance.id.desc()).first()
        att = active_att or latest_att

        rep_scoped = Visit.query.filter(Visit.rep_id == rep.id, visit_date_filter)
        visits_count = rep_scoped.count()
        met_count = rep_scoped.filter(Visit.outcome == 'met').count()
        orders_secured = rep_scoped.filter(Visit.has_order == True).count()
        dual_hits = rep_scoped.filter(Visit.has_order == True, Visit.has_payment == True).count()
        cash_rescues = rep_scoped.filter(Visit.has_payment == True, Visit.has_order == False).count()
        strike_rate = round((orders_secured / met_count * 100), 1) if met_count > 0 else 0.0

        last_visit = Visit.query.filter(
            Visit.rep_id == rep.id,
            Visit.check_in_time != None
        ).order_by(Visit.check_in_time.desc()).first()

        rep_activity.append({
            'rep': rep,
            'attendance': att,
            'visits_count': visits_count,
            'met_count': met_count,
            'orders_secured': orders_secured,
            'strike_rate': strike_rate,
            'dual_hits': dual_hits,
            'cash_rescues': cash_rescues,
            'last_visit': last_visit
        })

    # Sort scorecard by strike rate and dual-hits descending
    rep_activity.sort(key=lambda x: (x['dual_hits'], x['strike_rate'], x['orders_secured']), reverse=True)

    return render_template('admin/dashboard.html',
        total_reps=total_reps,
        total_customers=total_customers,
        timeframe=timeframe,
        time_label=time_label,
        total_scoped_visits=total_scoped_visits,
        total_met_visits=total_met_visits,
        total_order_visits=total_order_visits,
        team_strike_rate=team_strike_rate,
        total_dual_hits=total_dual_hits,
        total_cash_rescues=total_cash_rescues,
        today_attendance=today_attendance,
        today_orders=today_orders,
        today_collections=today_collections,
        recent_visits=recent_visits,
        rep_activity=rep_activity,
        today=today
    )


@admin_bp.route('/team')
@login_required
@admin_required
def team():
    reps = User.query.filter_by(role='rep').order_by(User.name).all()
    today = today_ist()
    rep_data = []
    for rep in reps:
        active_att = Attendance.query.filter_by(rep_id=rep.id, day_end=None).order_by(Attendance.id.desc()).first()
        latest_att = Attendance.query.filter_by(rep_id=rep.id, attendance_date=today).order_by(Attendance.id.desc()).first()
        att = active_att or latest_att
        visits_today = Visit.query.filter_by(rep_id=rep.id, visit_date=today).count()
        total_customers = Customer.query.filter_by(assigned_rep_id=rep.id, is_active=True).count()
        last_visit = Visit.query.filter(
            Visit.rep_id == rep.id,
            Visit.check_in_time != None
        ).order_by(Visit.check_in_time.desc()).first()
        rep_data.append({'rep': rep, 'attendance': att, 'visits_today': visits_today,
                         'total_customers': total_customers, 'last_visit': last_visit})
    return render_template('admin/team.html', rep_data=rep_data, today=today)


@admin_bp.route('/team/add', methods=['GET', 'POST'])
@login_required
@admin_required
def add_rep():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        username = (request.form.get('username') or request.form.get('email') or '').strip().lower()
        phone = request.form.get('phone', '').strip()
        password = request.form.get('password', '')
        role = request.form.get('role', 'rep')

        if not name or not username or not password:
            flash('Name, username and password are required.', 'danger')
            return render_template('admin/add_rep.html')

        if User.query.filter(db.or_(db.func.lower(User.username) == username, db.func.lower(User.email) == username)).first():
            flash('Username already registered.', 'danger')
            return render_template('admin/add_rep.html')

        user = User(name=name, username=username, email=None, phone=phone, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        flash(f'User {name} (@{username}) created successfully.', 'success')
        return redirect(url_for('admin.team'))

    return render_template('admin/add_rep.html')


@admin_bp.route('/team/<int:rep_id>/toggle', methods=['POST'])
@login_required
@admin_required
def toggle_rep(rep_id):
    rep = User.query.get_or_404(rep_id)
    rep.is_active = not rep.is_active
    db.session.commit()
    status = 'activated' if rep.is_active else 'deactivated'
    flash(f'{rep.name} has been {status}.', 'success')
    return redirect(url_for('admin.team'))


def _csv_response(filename, headers, rows):
    """Build a UTF-8 BOM CSV download response compatible with Excel."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(headers)
    writer.writerows(rows)
    csv_data = '\ufeff' + output.getvalue()
    return Response(
        csv_data,
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'}
    )


def _filter_visits_query():
    rep_id = request.args.get('rep_id', type=int)
    visit_type = request.args.get('visit_type', '')
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')

    query = Visit.query
    if rep_id:
        query = query.filter_by(rep_id=rep_id)
    if visit_type == 'dual_hit':
        query = query.filter(Visit.has_order == True, Visit.has_payment == True)
    elif visit_type == 'cash_rescue':
        query = query.filter(Visit.has_payment == True, Visit.has_order == False)
    elif visit_type == 'order_only':
        query = query.filter(Visit.has_order == True, Visit.has_payment == False)
    if start_date:
        query = query.filter(Visit.visit_date >= datetime.strptime(start_date, '%Y-%m-%d').date())
    if end_date:
        query = query.filter(Visit.visit_date <= datetime.strptime(end_date, '%Y-%m-%d').date())

    return query.order_by(Visit.visit_date.desc(), Visit.created_at.desc()), rep_id, visit_type, start_date, end_date


@admin_bp.route('/reports/visits')
@login_required
@admin_required
def reports_visits():
    query, rep_id, visit_type, start_date, end_date = _filter_visits_query()
    visits = query.limit(200).all()
    reps = User.query.filter_by(role='rep').all()
    return render_template('admin/reports_visits.html', visits=visits, reps=reps,
                           rep_id=rep_id, visit_type=visit_type, start_date=start_date, end_date=end_date)


@admin_bp.route('/reports/visits/export')
@login_required
@admin_required
def export_visits():
    query, _, _, _, _ = _filter_visits_query()
    visits = query.all()
    rows = []
    for v in visits:
        classification = (
            'Dual-Hit' if v.is_dual_hit else
            'Cash Rescue' if v.is_cash_rescue else
            'Order Only' if v.is_order_only else
            (v.outcome or 'visited').replace('_', ' ').title()
        )
        gps = f'{v.check_in_lat:.6f}, {v.check_in_lng:.6f}' if (v.check_in_lat and v.check_in_lng) else 'No GPS'
        rows.append([
            v.visit_date.strftime('%d/%m/%Y'),
            v.check_in_time.strftime('%H:%M') if v.check_in_time else '',
            v.rep.name if v.rep else '',
            v.customer.name if v.customer else '',
            v.customer.area or '' if v.customer else '',
            v.outcome or '',
            classification,
            gps,
            v.notes or ''
        ])
    filename = f"visits_report_{today_ist().strftime('%Y%m%d')}.csv"
    return _csv_response(
        filename,
        ['Date', 'Time (IST)', 'Sales Rep', 'Customer', 'Area', 'Outcome', 'Classification', 'GPS', 'Notes'],
        rows
    )


def _filter_orders_query():
    rep_id = request.args.get('rep_id', type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')

    query = Order.query
    if rep_id:
        query = query.filter_by(rep_id=rep_id)
    if start_date:
        query = query.filter(Order.order_date >= datetime.strptime(start_date, '%Y-%m-%d').date())
    if end_date:
        query = query.filter(Order.order_date <= datetime.strptime(end_date, '%Y-%m-%d').date())

    return query.order_by(Order.order_date.desc()), rep_id, start_date, end_date


@admin_bp.route('/reports/orders')
@login_required
@admin_required
def reports_orders():
    query, rep_id, start_date, end_date = _filter_orders_query()
    orders = query.limit(200).all()
    total_value = sum(o.total_amount for o in orders if o.status != 'no_order')
    reps = User.query.filter_by(role='rep').all()
    return render_template('admin/reports_orders.html', orders=orders, reps=reps,
                           total_value=total_value, rep_id=rep_id,
                           start_date=start_date, end_date=end_date)


@admin_bp.route('/reports/orders/export')
@login_required
@admin_required
def export_orders():
    query, _, _, _ = _filter_orders_query()
    orders = query.all()
    rows = []
    for o in orders:
        rows.append([
            o.order_date.strftime('%d/%m/%Y'),
            o.order_number,
            o.rep.name if o.rep else '',
            o.customer.name if o.customer else '',
            'No' if o.status == 'no_order' else 'Yes',
            f'{o.total_amount:.2f}' if o.total_amount else '0.00',
            o.status,
            o.notes or ''
        ])
    filename = f"orders_report_{today_ist().strftime('%Y%m%d')}.csv"
    return _csv_response(
        filename,
        ['Date', 'Order #', 'Sales Rep', 'Customer', 'Order Placed', 'Amount (INR)', 'Status', 'Notes'],
        rows
    )


def _filter_attendance_query():
    rep_id = request.args.get('rep_id', type=int)
    month = request.args.get('month', today_ist().strftime('%Y-%m'))

    query = Attendance.query
    if rep_id:
        query = query.filter_by(rep_id=rep_id)
    if month:
        try:
            year, m = map(int, month.split('-'))
            import calendar
            _, last_day = calendar.monthrange(year, m)
            start_d = date(year, m, 1)
            end_d = date(year, m, last_day)
            query = query.filter(Attendance.attendance_date >= start_d, Attendance.attendance_date <= end_d)
        except Exception:
            pass

    return query.order_by(Attendance.attendance_date.desc(), Attendance.day_start.desc(), Attendance.id.desc()), rep_id, month


@admin_bp.route('/reports/attendance')
@login_required
@admin_required
def reports_attendance():
    query, rep_id, month = _filter_attendance_query()
    records = query.all()
    reps = User.query.filter_by(role='rep').all()
    return render_template('admin/reports_attendance.html', records=records, reps=reps,
                           rep_id=rep_id, month=month)


@admin_bp.route('/reports/attendance/export')
@login_required
@admin_required
def export_attendance():
    query, _, month = _filter_attendance_query()
    records = query.all()
    rows = []
    for r in records:
        rows.append([
            r.attendance_date.strftime('%d/%m/%Y'),
            r.rep.name if r.rep else '',
            r.day_start.strftime('%H:%M') if r.day_start else '',
            r.day_end.strftime('%H:%M') if r.day_end else 'Active',
            f'{r.hours_worked()}',
            r.status
        ])
    safe_month = (month or today_ist().strftime('%Y-%m')).replace('/', '-')
    filename = f"attendance_report_{safe_month}.csv"
    return _csv_response(
        filename,
        ['Date', 'Sales Rep', 'Day Start (IST)', 'Day End (IST)', 'Hours Worked', 'Status'],
        rows
    )


def _parse_iso_date(raw):
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def _build_cleanup_queries(start_d, end_d):
    """Build filtered SQLAlchemy queries for each cleanable table within [start_d, end_d]."""
    def apply_date(q, col):
        if start_d:
            q = q.filter(col >= start_d)
        if end_d:
            q = q.filter(col <= end_d)
        return q

    return {
        'visits': apply_date(Visit.query, Visit.visit_date),
        'orders': apply_date(Order.query, Order.order_date),
        'payments': apply_date(Payment.query, Payment.collection_date),
        'attendance': apply_date(Attendance.query, Attendance.attendance_date),
    }


@admin_bp.route('/cleanup')
@login_required
@admin_required
def cleanup():
    start_str = request.args.get('start_date', '').strip()
    end_str = request.args.get('end_date', '').strip()
    start_d = _parse_iso_date(start_str)
    end_d = _parse_iso_date(end_str)

    counts = None
    if start_d or end_d:
        if start_d and end_d and start_d > end_d:
            flash('From Date cannot be after To Date.', 'warning')
        else:
            queries = _build_cleanup_queries(start_d, end_d)
            counts = {k: q.count() for k, q in queries.items()}
            counts['total'] = sum(counts.values())

    legacy_gps_count = RepLocation.query.count()
    today = today_ist()
    presets = {
        'older_3m': (today - timedelta(days=90)).strftime('%Y-%m-%d'),
        'older_6m': (today - timedelta(days=180)).strftime('%Y-%m-%d'),
        'older_1y': (today - timedelta(days=365)).strftime('%Y-%m-%d'),
    }

    return render_template(
        'admin/cleanup.html',
        start_date=start_str,
        end_date=end_str,
        counts=counts,
        legacy_gps_count=legacy_gps_count,
        presets=presets,
        today=today
    )


@admin_bp.route('/cleanup/export')
@login_required
@admin_required
def cleanup_export():
    start_str = request.args.get('start_date', '').strip()
    end_str = request.args.get('end_date', '').strip()
    start_d = _parse_iso_date(start_str)
    end_d = _parse_iso_date(end_str)

    if not (start_d or end_d):
        flash('Please select a date range before exporting backup.', 'warning')
        return redirect(url_for('admin.cleanup'))

    queries = _build_cleanup_queries(start_d, end_d)
    zip_buffer = io.BytesIO()

    def write_csv_to_zip(zf, name, headers, rows):
        sio = io.StringIO()
        writer = csv.writer(sio)
        writer.writerow(headers)
        writer.writerows(rows)
        zf.writestr(name, ('\ufeff' + sio.getvalue()).encode('utf-8'))

    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        visit_rows = [
            [
                v.visit_date.strftime('%d/%m/%Y'),
                v.check_in_time.strftime('%H:%M') if v.check_in_time else '',
                v.rep.name if v.rep else '',
                v.customer.name if v.customer else '',
                v.outcome or '',
                'Yes' if v.has_order else 'No',
                'Yes' if v.has_payment else 'No',
                v.notes or ''
            ]
            for v in queries['visits'].order_by(Visit.visit_date.asc()).all()
        ]
        write_csv_to_zip(zf, 'visits.csv', ['Date', 'Time', 'Rep', 'Customer', 'Outcome', 'Order?', 'Payment?', 'Notes'], visit_rows)

        order_rows = [
            [
                o.order_date.strftime('%d/%m/%Y'),
                o.order_number,
                o.rep.name if o.rep else '',
                o.customer.name if o.customer else '',
                f'{o.total_amount:.2f}' if o.total_amount else '0.00',
                o.status,
                o.notes or ''
            ]
            for o in queries['orders'].order_by(Order.order_date.asc()).all()
        ]
        write_csv_to_zip(zf, 'orders.csv', ['Date', 'Order #', 'Rep', 'Customer', 'Amount', 'Status', 'Notes'], order_rows)

        payment_rows = [
            [
                p.collection_date.strftime('%d/%m/%Y'),
                p.rep.name if p.rep else '',
                p.customer.name if p.customer else '',
                p.cheque_number,
                f'{p.cheque_amount:.2f}',
                p.cheque_date.strftime('%d/%m/%Y'),
                p.bank_name or '',
                p.notes or ''
            ]
            for p in queries['payments'].order_by(Payment.collection_date.asc()).all()
        ]
        write_csv_to_zip(zf, 'payments.csv', ['Collection Date', 'Rep', 'Customer', 'Cheque #', 'Amount', 'Cheque Date', 'Bank', 'Notes'], payment_rows)

        att_rows = [
            [
                a.attendance_date.strftime('%d/%m/%Y'),
                a.rep.name if a.rep else '',
                a.day_start.strftime('%H:%M') if a.day_start else '',
                a.day_end.strftime('%H:%M') if a.day_end else '',
                f'{a.hours_worked()}',
                a.status
            ]
            for a in queries['attendance'].order_by(Attendance.attendance_date.asc()).all()
        ]
        write_csv_to_zip(zf, 'attendance.csv', ['Date', 'Rep', 'Day Start', 'Day End', 'Hours', 'Status'], att_rows)

    zip_buffer.seek(0)
    label = f"{start_str or 'start'}_to_{end_str or 'end'}"
    return Response(
        zip_buffer.getvalue(),
        mimetype='application/zip',
        headers={'Content-Disposition': f'attachment; filename="traceit_backup_{label}.zip"'}
    )


@admin_bp.route('/cleanup/purge', methods=['POST'])
@login_required
@admin_required
def cleanup_purge():
    start_str = request.form.get('start_date', '').strip()
    end_str = request.form.get('end_date', '').strip()
    start_d = _parse_iso_date(start_str)
    end_d = _parse_iso_date(end_str)

    targets = request.form.getlist('targets')
    purge_legacy_gps = request.form.get('purge_legacy_gps') == 'yes'

    if not targets and not purge_legacy_gps:
        flash('Please select at least one data category to clean up.', 'warning')
        return redirect(url_for('admin.cleanup', start_date=start_str, end_date=end_str))

    if targets and not (start_d or end_d):
        flash('Please select a valid date range before purging records.', 'danger')
        return redirect(url_for('admin.cleanup'))

    if start_d and end_d and start_d > end_d:
        flash('Invalid date range: From Date cannot be after To Date.', 'danger')
        return redirect(url_for('admin.cleanup', start_date=start_str, end_date=end_str))

    deleted_summary = []
    if targets:
        queries = _build_cleanup_queries(start_d, end_d)
        for key, label in [('visits', 'Visits'), ('orders', 'Orders'), ('payments', 'Payments'), ('attendance', 'Attendance')]:
            if key in targets:
                count = queries[key].delete(synchronize_session=False)
                deleted_summary.append(f'{count} {label}')

    if purge_legacy_gps:
        gps_count = RepLocation.query.delete(synchronize_session=False)
        deleted_summary.append(f'{gps_count} Legacy GPS Logs')

    db.session.commit()
    flash(f"Cleanup complete! Deleted: {', '.join(deleted_summary)}.", 'success')
    return redirect(url_for('admin.cleanup', start_date=start_str, end_date=end_str))
