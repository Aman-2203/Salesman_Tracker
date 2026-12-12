from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from app.models import Visit, Customer, Order, Payment, Attendance, User
from app import db
from app.timezone_utils import now_ist, today_ist
from datetime import datetime, date
import uuid

visits_bp = Blueprint('visits', __name__)


@visits_bp.route('/')
@login_required
def list_visits():
    today = today_ist()
    q = request.args.get('q', '').strip()
    outcome = request.args.get('outcome', '').strip()
    visit_type = request.args.get('type', '').strip()
    date_filter = request.args.get('date', '').strip()
    rep_filter = request.args.get('rep_id', type=int)

    query = Visit.query
    if current_user.role != 'admin':
        query = query.filter(Visit.rep_id == current_user.id)
    elif rep_filter:
        query = query.filter(Visit.rep_id == rep_filter)

    if outcome:
        query = query.filter(Visit.outcome == outcome)

    if visit_type == 'dual_hit':
        query = query.filter(Visit.has_order == True, Visit.has_payment == True)
    elif visit_type == 'cash_rescue':
        query = query.filter(Visit.has_payment == True, Visit.has_order == False)
    elif visit_type == 'order_only':
        query = query.filter(Visit.has_order == True, Visit.has_payment == False)

    if date_filter:
        try:
            # Handle dd/mm/yyyy or yyyy-mm-dd
            if '/' in date_filter:
                parts = date_filter.split('/')
                parsed_date = date(int(parts[2]), int(parts[1]), int(parts[0]))
            else:
                parsed_date = datetime.strptime(date_filter, '%Y-%m-%d').date()
            query = query.filter(Visit.visit_date == parsed_date)
        except Exception:
            pass

    if q:
        search_pattern = f'%{q}%'
        query = query.join(Customer).filter(
            db.or_(
                Customer.name.ilike(search_pattern),
                Customer.area.ilike(search_pattern),
                Customer.phone.ilike(search_pattern),
                Visit.notes.ilike(search_pattern)
            )
        )

    visits = query.order_by(Visit.visit_date.desc(), Visit.check_in_time.desc(), Visit.id.desc()).limit(200).all()
    reps = User.query.filter_by(role='rep', is_active=True).order_by(User.name).all() if current_user.role == 'admin' else []

    return render_template(
        'visits/list.html',
        visits=visits,
        today=today,
        reps=reps,
        selected_q=q,
        selected_outcome=outcome,
        selected_type=visit_type,
        selected_date=date_filter,
        selected_rep=rep_filter
    )


@visits_bp.route('/new', methods=['GET', 'POST'])
@visits_bp.route('/record', methods=['GET', 'POST'])
@login_required
def record_visit():
    """Unified Visit -> Order -> Payment Collection workflow."""
    if current_user.role == 'rep':
        active_attendance = Attendance.query.filter_by(
            rep_id=current_user.id,
            day_end=None
        ).first()
        if not active_attendance:
            flash('Please start your day before recording customer visits.', 'warning')
            return redirect(url_for('rep.dashboard'))

    if request.method == 'POST':
        customer_id = request.form.get('customer_id', type=int)
        if not customer_id:
            flash('Please select a customer.', 'danger')
            return redirect(url_for('visits.record_visit'))

        customer = Customer.query.get_or_404(customer_id)
        lat = request.form.get('lat', type=float)
        lng = request.form.get('lng', type=float)

        if lat is None or lng is None or not (-90 <= lat <= 90) or not (-180 <= lng <= 180) or (lat == 0.0 and lng == 0.0):
            flash('GPS location is required to record a visit. Please enable location access and capture GPS.', 'danger')
            return redirect(url_for('visits.record_visit', customer_id=customer_id))

        outcome = request.form.get('outcome', 'met')
        notes = request.form.get('notes', '').strip()

        now = now_ist()
        today = today_ist()

        # 1. Create Visit Record with location & time in GMT+5:30
        visit = Visit(
            rep_id=current_user.id,
            customer_id=customer_id,
            visit_date=today,
            check_in_time=now,
            check_in_lat=lat,
            check_in_lng=lng,
            check_out_time=now,
            check_out_lat=lat,
            check_out_lng=lng,
            status='completed',
            outcome=outcome,
            notes=notes
        )
        db.session.add(visit)
        db.session.flush()

        messages = [f'Visit to {customer.name} recorded!']

        # 2. Unified Order Booking (if placed)
        order_placed = request.form.get('order_placed', 'no')
        if order_placed == 'yes':
            visit.has_order = True
            order_amount = request.form.get('order_amount', type=float) or 0.0
            order_status = 'confirmed' if order_amount > 0 else 'pending'
            order = Order(
                rep_id=current_user.id,
                customer_id=customer_id,
                order_date=today,
                order_number=f'ORD-{now.strftime("%Y%m%d")}-{str(uuid.uuid4())[:6].upper()}',
                total_amount=order_amount,
                status=order_status,
                notes=f'From Visit #{visit.id}: {notes}' if notes else f'From Visit #{visit.id}'
            )
            order.items = []
            db.session.add(order)
            if order_amount > 0:
                messages.append(f'Order booked (₹{order_amount:,.2f})')
            else:
                messages.append('Order booked (Amount pending admin entry)')

        # 3. Unified Payment Collection (NEFT/RTGS/UPI direct entry or Multiple Cheques)
        payment_collected = request.form.get('payment_collected', 'no')
        if payment_collected == 'yes':
            payment_mode = request.form.get('payment_mode', 'cheque').strip().lower()
            if payment_mode in ('digital', 'neft', 'rtgs', 'upi'):
                direct_amt = request.form.get('direct_amount', type=float) or 0.0
                if direct_amt > 0:
                    direct_ref = request.form.get('direct_ref', '').strip()
                    payment = Payment(
                        rep_id=current_user.id,
                        customer_id=customer_id,
                        collection_date=today,
                        cheque_number=direct_ref,
                        cheque_amount=direct_amt,
                        cheque_date=today,
                        bank_name='NEFT / RTGS / UPI',
                        notes=f'From Visit #{visit.id} (NEFT / RTGS / UPI): {notes}' if notes else f'From Visit #{visit.id} (NEFT / RTGS / UPI)'
                    )
                    db.session.add(payment)
                    visit.has_payment = True
                    messages.append(f'NEFT / RTGS / UPI collected (₹{direct_amt:,.2f})')
            else:
                amounts = request.form.getlist('cheque_amount[]')
                cheque_numbers = request.form.getlist('cheque_number[]')
                cheque_dates = request.form.getlist('cheque_date[]')
                bank_names = request.form.getlist('bank_name[]')

                # Fallback for single legacy input if form posted scalar names
                if not amounts and request.form.get('payment_amount'):
                    amounts = [request.form.get('payment_amount')]
                    cheque_numbers = [request.form.get('cheque_number', '')]
                    cheque_dates = [request.form.get('cheque_date', '')]
                    bank_names = [request.form.get('bank_name', '')]

                collected_count = 0
                total_collected = 0.0

                for i in range(len(amounts)):
                    amt_str = amounts[i].strip() if i < len(amounts) else ''
                    if not amt_str:
                        continue
                    try:
                        amt = float(amt_str)
                    except (ValueError, TypeError):
                        continue
                    if amt <= 0:
                        continue

                    chq_num = cheque_numbers[i].strip() if i < len(cheque_numbers) and cheque_numbers[i] else f'COL-{now.strftime("%H%M%S")}-{i+1}'
                    bank = bank_names[i].strip() if i < len(bank_names) and bank_names[i] else ''

                    # Parse cheque date (supports current date and post-dated cheques PDC)
                    c_date = today
                    if i < len(cheque_dates) and cheque_dates[i]:
                        try:
                            raw_date = cheque_dates[i].strip()
                            if '/' in raw_date:
                                parts = raw_date.split('/')
                                c_date = date(int(parts[2]), int(parts[1]), int(parts[0]))
                            else:
                                c_date = datetime.strptime(raw_date, '%Y-%m-%d').date()
                        except (ValueError, TypeError):
                            c_date = today

                    payment = Payment(
                        rep_id=current_user.id,
                        customer_id=customer_id,
                        collection_date=today,
                        cheque_number=chq_num,
                        cheque_amount=amt,
                        cheque_date=c_date,
                        bank_name=bank,
                        notes=f'From Visit #{visit.id}: {notes}' if notes else f'From Visit #{visit.id}'
                    )
                    db.session.add(payment)
                    collected_count += 1
                    total_collected += amt

                if collected_count > 0:
                    visit.has_payment = True
                    cheque_word = 'Cheque' if collected_count == 1 else 'Cheques'
                    messages.append(f'{collected_count} {cheque_word} collected (₹{total_collected:,.2f})')

        db.session.commit()
        flash(' · '.join(messages), 'success')
        return redirect(url_for('rep.dashboard'))

    # GET Request: ANY salesman can see and visit ANY customer
    selected_customer_id = request.args.get('customer_id', type=int)
    customers = Customer.query.filter_by(is_active=True).order_by(Customer.name).all()

    return render_template(
        'visits/record_visit.html',
        customers=customers,
        selected_customer_id=selected_customer_id,
        today=today_ist()
    )
