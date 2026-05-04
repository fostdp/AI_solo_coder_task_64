import random
import string
import uuid
from datetime import datetime, timedelta
from functools import wraps
from sqlalchemy.exc import IntegrityError
from flask import Flask, render_template, request, redirect, url_for, flash, session, make_response, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from config import Config

app = Flask(__name__)
app.config.from_object(Config)
db = SQLAlchemy(app)

shop_login_manager = LoginManager(app)
shop_login_manager.login_view = 'login'
shop_login_manager.login_message = '请先登录'

customer_login_manager = LoginManager()
customer_login_manager.init_app(app)
customer_login_manager.login_view = 'customer_login'
customer_login_manager.login_message = '请先登录'


class Shop(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(256))
    contact = db.Column(db.String(50))
    address = db.Column(db.String(200))
    phone = db.Column(db.String(20))
    business_hours = db.Column(db.String(100))
    description = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    coupons_issued = db.relationship('Coupon', backref='issuer', lazy='dynamic')
    coupons_redeemed = db.relationship('Redemption', backref='redeemer', lazy='dynamic')
    
    @property
    def password(self):
        raise AttributeError('password is not a readable attribute')
    
    @password.setter
    def password(self, password):
        self.password_hash = generate_password_hash(
            password, 
            method='pbkdf2:sha256',
            salt_length=16
        )
    
    def set_password(self, password):
        self.password = password
    
    def check_password(self, password):
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)
    
    def get_conversion_rate(self):
        issued = self.coupons_issued.count()
        if issued == 0:
            return 0
        redeemed = db.session.query(Redemption).join(Coupon).filter(Coupon.issuer_id == self.id).count()
        return round(redeemed / issued * 100, 1)


class Customer(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    phone = db.Column(db.String(20), unique=True, nullable=False)
    nickname = db.Column(db.String(50))
    password_hash = db.Column(db.String(256))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    claimed_coupons = db.relationship('CustomerCoupon', backref='customer', lazy='dynamic')
    
    @property
    def password(self):
        raise AttributeError('password is not a readable attribute')
    
    @password.setter
    def password(self, password):
        self.password_hash = generate_password_hash(
            password, 
            method='pbkdf2:sha256',
            salt_length=16
        )
    
    def set_password(self, password):
        self.password = password
    
    def check_password(self, password):
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)


class Coupon(db.Model):
    DISCOUNT_FIXED = 'fixed'
    DISCOUNT_PERCENTAGE = 'percentage'
    
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    issuer_id = db.Column(db.Integer, db.ForeignKey('shop.id'), nullable=False)
    description = db.Column(db.String(200))
    discount_type = db.Column(db.String(20), default=DISCOUNT_FIXED)
    min_amount = db.Column(db.Float, default=0)
    discount_value = db.Column(db.Float, default=0)
    max_uses = db.Column(db.Integer, default=1)
    current_uses = db.Column(db.Integer, default=0)
    is_public = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime)
    status = db.Column(db.String(20), default='active')
    
    redemptions = db.relationship('Redemption', backref='coupon', lazy='dynamic')
    customer_claims = db.relationship('CustomerCoupon', backref='coupon', lazy='dynamic')
    
    def is_expired(self):
        if self.expires_at:
            return datetime.utcnow() > self.expires_at
        return False
    
    def is_used(self):
        return self.status == 'used' or self.current_uses >= self.max_uses
    
    def can_use(self):
        if self.status != 'active':
            return False
        if self.is_expired():
            return False
        if self.current_uses >= self.max_uses:
            return False
        return True
    
    def get_discount_display(self):
        if self.discount_type == self.DISCOUNT_PERCENTAGE:
            return f'{self.discount_value}折'
        else:
            if self.min_amount > 0:
                return f'满{self.min_amount}减{self.discount_value}'
            else:
                return f'减{self.discount_value}'
    
    def calculate_discount(self, total_amount):
        if not self.can_use():
            return 0
        if total_amount < self.min_amount:
            return 0
        if self.discount_type == self.DISCOUNT_PERCENTAGE:
            return round(total_amount * (1 - self.discount_value / 10), 2)
        else:
            return min(self.discount_value, total_amount)


class CustomerCoupon(db.Model):
    STATUS_CLAIMED = 'claimed'
    STATUS_USED = 'used'
    STATUS_EXPIRED = 'expired'
    
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey('customer.id'), nullable=False)
    coupon_id = db.Column(db.Integer, db.ForeignKey('coupon.id'), nullable=False)
    claimed_at = db.Column(db.DateTime, default=datetime.utcnow)
    used_at = db.Column(db.DateTime)
    status = db.Column(db.String(20), default=STATUS_CLAIMED)
    
    redemption_id = db.Column(db.Integer, db.ForeignKey('redemption.id'))
    redemption = db.relationship('Redemption', backref='customer_coupon', uselist=False)
    
    def is_valid(self):
        if self.status != self.STATUS_CLAIMED:
            return False
        coupon = Coupon.query.get(self.coupon_id)
        if not coupon:
            return False
        return coupon.can_use()


class Redemption(db.Model):
    __table_args__ = (
        db.UniqueConstraint('coupon_id', name='uq_redemption_coupon'),
    )
    id = db.Column(db.Integer, primary_key=True)
    coupon_id = db.Column(db.Integer, db.ForeignKey('coupon.id'), nullable=False)
    redeemer_id = db.Column(db.Integer, db.ForeignKey('shop.id'), nullable=False)
    customer_id = db.Column(db.Integer, db.ForeignKey('customer.id'))
    redeemed_at = db.Column(db.DateTime, default=datetime.utcnow)
    original_amount = db.Column(db.Float, default=0.0)
    discount_amount = db.Column(db.Float, default=0.0)
    amount = db.Column(db.Float, default=0.0)
    notes = db.Column(db.String(200))


@shop_login_manager.user_loader
def load_shop(user_id):
    return Shop.query.get(int(user_id))


@customer_login_manager.user_loader
def load_customer(user_id):
    return Customer.query.get(int(user_id))


def shop_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('login'))
        if not isinstance(current_user, Shop):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


def customer_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('customer_login'))
        if not isinstance(current_user, Customer):
            return redirect(url_for('customer_login'))
        return f(*args, **kwargs)
    return decorated_function


def generate_coupon_code(length=12):
    chars = string.ascii_uppercase + string.digits
    while True:
        prefix = ''.join(random.choice(chars) for _ in range(4))
        suffix = ''.join(random.choice(chars) for _ in range(length - 4))
        code = f"{prefix}-{suffix[:4]}-{suffix[4:]}" if length >= 8 else f"{prefix}{suffix}"
        if not Coupon.query.filter_by(code=code).first():
            return code


def generate_unique_codes(quantity, length=12):
    chars = string.ascii_uppercase + string.digits
    generated = set()
    result = []
    
    while len(result) < quantity:
        prefix = ''.join(random.choice(chars) for _ in range(4))
        middle = ''.join(random.choice(chars) for _ in range(4))
        suffix = ''.join(random.choice(chars) for _ in range(4))
        code = f"{prefix}-{middle}-{suffix}"
        
        if code not in generated:
            if not Coupon.query.filter_by(code=code).first():
                generated.add(code)
                result.append(code)
    
    return result


@app.route('/')
def home():
    if current_user.is_authenticated:
        if isinstance(current_user, Shop):
            return redirect(url_for('index'))
        else:
            return redirect(url_for('customer_index'))
    return redirect(url_for('customer_index'))


@app.route('/shop')
@login_required
@shop_required
def index():
    issued_coupons = Coupon.query.filter_by(issuer_id=current_user.id).order_by(Coupon.created_at.desc()).limit(10).all()
    recent_redemptions = Redemption.query.filter_by(redeemer_id=current_user.id).order_by(Redemption.redeemed_at.desc()).limit(10).all()
    
    total_issued = Coupon.query.filter_by(issuer_id=current_user.id).count()
    total_redeemed_by_me = Redemption.query.filter_by(redeemer_id=current_user.id).count()
    my_coupons_redeemed = db.session.query(Redemption).join(Coupon).filter(Coupon.issuer_id == current_user.id).count()
    
    return render_template('index.html',
                         issued_coupons=issued_coupons,
                         recent_redemptions=recent_redemptions,
                         total_issued=total_issued,
                         total_redeemed_by_me=total_redeemed_by_me,
                         my_coupons_redeemed=my_coupons_redeemed)


@app.route('/shop/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated and isinstance(current_user, Shop):
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        shop = Shop.query.filter_by(username=username).first()
        
        if shop and shop.check_password(password):
            login_user(shop)
            flash('登录成功！', 'success')
            next_page = request.args.get('next')
            return redirect(next_page or url_for('index'))
        else:
            flash('用户名或密码错误', 'danger')
    
    return render_template('login.html')


@app.route('/shop/logout')
@login_required
@shop_required
def logout():
    logout_user()
    flash('已退出登录', 'info')
    return redirect(url_for('login'))


@app.route('/shop/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated and isinstance(current_user, Shop):
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        name = request.form.get('name')
        username = request.form.get('username')
        password = request.form.get('password')
        contact = request.form.get('contact')
        phone = request.form.get('phone')
        address = request.form.get('address')
        
        if Shop.query.filter_by(username=username).first():
            flash('用户名已存在', 'danger')
            return redirect(url_for('register'))
        
        if Shop.query.filter_by(name=name).first():
            flash('店铺名称已存在', 'danger')
            return redirect(url_for('register'))
        
        shop = Shop(name=name, username=username, contact=contact, phone=phone, address=address)
        shop.set_password(password)
        db.session.add(shop)
        db.session.commit()
        
        flash('注册成功！请登录', 'success')
        return redirect(url_for('login'))
    
    return render_template('register.html')


@app.route('/shop/generate', methods=['GET', 'POST'])
@login_required
@shop_required
def generate():
    if request.method == 'POST':
        quantity = int(request.form.get('quantity', 10))
        description = request.form.get('description', '')
        discount_type = request.form.get('discount_type', Coupon.DISCOUNT_FIXED)
        min_amount = float(request.form.get('min_amount', 0) or 0)
        discount_value = float(request.form.get('discount_value', 0) or 0)
        max_uses = int(request.form.get('max_uses', 1))
        is_public = request.form.get('is_public') == 'on'
        days_valid = int(request.form.get('days_valid', 30))
        
        expires_at = datetime.utcnow() + timedelta(days=days_valid) if days_valid > 0 else None
        
        actual_quantity = min(quantity, 100)
        codes = generate_unique_codes(actual_quantity)
        
        new_coupons = []
        for code in codes:
            coupon = Coupon(
                code=code,
                issuer_id=current_user.id,
                description=description,
                discount_type=discount_type,
                min_amount=min_amount,
                discount_value=discount_value,
                max_uses=max_uses,
                is_public=is_public,
                expires_at=expires_at
            )
            db.session.add(coupon)
            new_coupons.append(coupon)
        
        try:
            db.session.commit()
            flash(f'成功生成 {len(new_coupons)} 个券码！', 'success')
            return render_template('generate_result.html', coupons=new_coupons)
        except IntegrityError:
            db.session.rollback()
            flash('券码生成时发生冲突，请重试', 'danger')
            return redirect(url_for('generate'))
    
    return render_template('generate.html')


@app.route('/shop/my_coupons')
@login_required
@shop_required
def my_coupons():
    page = request.args.get('page', 1, type=int)
    status = request.args.get('status', 'all')
    
    query = Coupon.query.filter_by(issuer_id=current_user.id)
    
    if status == 'active':
        query = query.filter(Coupon.status == 'active', Coupon.current_uses < Coupon.max_uses)
    elif status == 'used':
        query = query.filter(db.or_(Coupon.status == 'used', Coupon.current_uses >= Coupon.max_uses))
    elif status == 'expired':
        query = query.filter(Coupon.expires_at < datetime.utcnow())
    
    coupons = query.order_by(Coupon.created_at.desc()).paginate(page=page, per_page=20, error_out=False)
    
    return render_template('my_coupons.html', coupons=coupons, current_status=status)


@app.route('/shop/redeem', methods=['GET', 'POST'])
@login_required
@shop_required
def redeem():
    if request.method == 'POST':
        code = request.form.get('code', '').strip().upper()
        code = code.replace('-', '')
        if len(code) == 12:
            code = f"{code[:4]}-{code[4:8]}-{code[8:]}"
        
        original_amount = float(request.form.get('original_amount', 0) or 0)
        notes = request.form.get('notes', '')
        
        coupon = Coupon.query.filter_by(code=code).first()
        
        if not coupon:
            flash('券码不存在', 'danger')
            return redirect(url_for('redeem'))
        
        if coupon.issuer_id == current_user.id:
            flash('不能核销自己店铺发放的券码', 'danger')
            return redirect(url_for('redeem'))
        
        if not coupon.can_use():
            flash('该券码已被使用或已过期', 'danger')
            return redirect(url_for('redeem'))
        
        if coupon.status != 'active':
            flash('该券码已失效', 'danger')
            return redirect(url_for('redeem'))
        
        discount_amount = coupon.calculate_discount(original_amount)
        final_amount = original_amount - discount_amount
        
        try:
            redemption = Redemption(
                coupon_id=coupon.id,
                redeemer_id=current_user.id,
                original_amount=original_amount,
                discount_amount=discount_amount,
                amount=final_amount,
                notes=notes
            )
            coupon.current_uses += 1
            if coupon.current_uses >= coupon.max_uses:
                coupon.status = 'used'
            
            db.session.add(redemption)
            db.session.commit()
            
            flash(f'核销成功！优惠 {discount_amount} 元，实付 {final_amount} 元', 'success')
            return redirect(url_for('redeem_history'))
        except IntegrityError:
            db.session.rollback()
            flash('该券码已被使用（并发冲突）', 'danger')
            return redirect(url_for('redeem'))
    
    return render_template('redeem.html')


@app.route('/shop/redeem_history')
@login_required
@shop_required
def redeem_history():
    page = request.args.get('page', 1, type=int)
    redemptions = Redemption.query.filter_by(redeemer_id=current_user.id).order_by(Redemption.redeemed_at.desc()).paginate(page=page, per_page=20, error_out=False)
    return render_template('redeem_history.html', redemptions=redemptions)


@app.route('/shop/report')
@login_required
@shop_required
def report():
    shops = Shop.query.filter(Shop.id != current_user.id).all()
    
    stats = {
        'total_issued': Coupon.query.filter_by(issuer_id=current_user.id).count(),
        'total_redeemed': db.session.query(Redemption).join(Coupon).filter(Coupon.issuer_id == current_user.id).count(),
        'total_redeemed_by_me': Redemption.query.filter_by(redeemer_id=current_user.id).count(),
    }
    
    my_coupons_redeemed = db.session.query(
        Shop.name.label('shop_name'),
        db.func.count(Redemption.id).label('count'),
        db.func.sum(Redemption.amount).label('total_amount')
    ).join(Coupon, Redemption.coupon_id == Coupon.id
    ).join(Shop, Redemption.redeemer_id == Shop.id
    ).filter(Coupon.issuer_id == current_user.id
    ).group_by(Shop.id, Shop.name).all()
    
    others_coupons_redeemed = db.session.query(
        Shop.name.label('shop_name'),
        db.func.count(Redemption.id).label('count'),
        db.func.sum(Redemption.amount).label('total_amount')
    ).join(Coupon, Redemption.coupon_id == Coupon.id
    ).join(Shop, Coupon.issuer_id == Shop.id
    ).filter(Redemption.redeemer_id == current_user.id
    ).group_by(Shop.id, Shop.name).all()
    
    return render_template('report.html',
                         stats=stats,
                         shops=shops,
                         my_coupons_redeemed=my_coupons_redeemed,
                         others_coupons_redeemed=others_coupons_redeemed)


@app.route('/shop/stats')
@login_required
@shop_required
def stats():
    hour_stats = db.session.query(
        db.func.strftime('%H', Redemption.redeemed_at).label('hour'),
        db.func.count(Redemption.id).label('count')
    ).filter(Redemption.redeemer_id == current_user.id
    ).group_by(db.func.strftime('%H', Redemption.redeemed_at)
    ).all()
    
    hour_data = [{'hour': h, 'count': 0} for h in range(24)]
    for stat in hour_stats:
        hour = int(stat.hour)
        for item in hour_data:
            if item['hour'] == hour:
                item['count'] = stat.count
                break
    
    shop_stats = db.session.query(
        Shop.name.label('shop_name'),
        Shop.id.label('shop_id'),
        db.func.count(Coupon.id).label('issued'),
        db.func.count(Redemption.id).label('redeemed')
    ).join(Coupon, Redemption.coupon_id == Coupon.id
    ).join(Shop, Coupon.issuer_id == Shop.id
    ).filter(Redemption.redeemer_id == current_user.id
    ).group_by(Shop.id, Shop.name).all()
    
    conversion_data = []
    for stat in shop_stats:
        rate = round(stat.redeemed / stat.issued * 100, 1) if stat.issued > 0 else 0
        conversion_data.append({
            'shop_name': stat.shop_name,
            'shop_id': stat.shop_id,
            'issued': stat.issued,
            'redeemed': stat.redeemed,
            'rate': rate
        })
    
    return render_template('stats.html', 
                         hour_data=hour_data, 
                         conversion_data=conversion_data)


@app.route('/shop/shop/<int:shop_id>')
@login_required
@shop_required
def shop_detail(shop_id):
    shop = Shop.query.get_or_404(shop_id)
    
    coupons_issued = Coupon.query.filter_by(issuer_id=shop_id).count()
    coupons_redeemed = db.session.query(Redemption).join(Coupon).filter(Coupon.issuer_id == shop_id).count()
    
    my_redeemed_theirs = Redemption.query.join(Coupon).filter(
        Coupon.issuer_id == shop_id,
        Redemption.redeemer_id == current_user.id
    ).count()
    
    their_redeemed_mine = Redemption.query.join(Coupon).filter(
        Coupon.issuer_id == current_user.id,
        Redemption.redeemer_id == shop_id
    ).count()
    
    return render_template('shop_detail.html',
                         shop=shop,
                         coupons_issued=coupons_issued,
                         coupons_redeemed=coupons_redeemed,
                         my_redeemed_theirs=my_redeemed_theirs,
                         their_redeemed_mine=their_redeemed_mine)


@app.route('/m')
def customer_index():
    public_coupons = Coupon.query.filter_by(
        is_public=True, 
        status='active'
    ).filter(
        db.or_(Coupon.expires_at == None, Coupon.expires_at > datetime.utcnow())
    ).order_by(Coupon.created_at.desc()).limit(20).all()
    
    shops = Shop.query.filter_by(is_active=True).all()
    
    my_coupons = []
    if current_user.is_authenticated and isinstance(current_user, Customer):
        my_coupons = CustomerCoupon.query.filter_by(
            customer_id=current_user.id,
            status=CustomerCoupon.STATUS_CLAIMED
        ).join(Coupon).filter(
            db.or_(Coupon.expires_at == None, Coupon.expires_at > datetime.utcnow())
        ).all()
    
    return render_template('customer/index.html',
                         public_coupons=public_coupons,
                         shops=shops,
                         my_coupons=my_coupons)


@app.route('/m/login', methods=['GET', 'POST'])
def customer_login():
    if current_user.is_authenticated and isinstance(current_user, Customer):
        return redirect(url_for('customer_index'))
    
    if request.method == 'POST':
        phone = request.form.get('phone')
        password = request.form.get('password')
        customer = Customer.query.filter_by(phone=phone).first()
        
        if customer and customer.check_password(password):
            login_user(customer)
            flash('登录成功！', 'success')
            next_page = request.args.get('next')
            return redirect(next_page or url_for('customer_index'))
        else:
            flash('手机号或密码错误', 'danger')
    
    return render_template('customer/login.html')


@app.route('/m/logout')
@login_required
@customer_required
def customer_logout():
    logout_user()
    flash('已退出登录', 'info')
    return redirect(url_for('customer_index'))


@app.route('/m/register', methods=['GET', 'POST'])
def customer_register():
    if current_user.is_authenticated and isinstance(current_user, Customer):
        return redirect(url_for('customer_index'))
    
    if request.method == 'POST':
        phone = request.form.get('phone')
        password = request.form.get('password')
        nickname = request.form.get('nickname', '')
        
        if Customer.query.filter_by(phone=phone).first():
            flash('该手机号已注册', 'danger')
            return redirect(url_for('customer_register'))
        
        customer = Customer(phone=phone, nickname=nickname)
        customer.set_password(password)
        db.session.add(customer)
        db.session.commit()
        
        flash('注册成功！请登录', 'success')
        return redirect(url_for('customer_login'))
    
    return render_template('customer/register.html')


@app.route('/m/my_coupons')
@login_required
@customer_required
def customer_my_coupons():
    status = request.args.get('status', 'available')
    
    query = CustomerCoupon.query.filter_by(customer_id=current_user.id)
    
    if status == 'available':
        query = query.filter_by(status=CustomerCoupon.STATUS_CLAIMED).join(Coupon).filter(
            db.or_(Coupon.expires_at == None, Coupon.expires_at > datetime.utcnow())
        )
    elif status == 'used':
        query = query.filter_by(status=CustomerCoupon.STATUS_USED)
    elif status == 'expired':
        query = query.join(Coupon).filter(
            CustomerCoupon.status == CustomerCoupon.STATUS_CLAIMED,
            Coupon.expires_at < datetime.utcnow()
        )
    
    customer_coupons = query.order_by(CustomerCoupon.claimed_at.desc()).all()
    
    return render_template('customer/my_coupons.html',
                         customer_coupons=customer_coupons,
                         current_status=status)


@app.route('/m/claim', methods=['POST'])
@login_required
@customer_required
def customer_claim():
    code = request.form.get('code', '').strip().upper()
    code = code.replace('-', '')
    if len(code) == 12:
        code = f"{code[:4]}-{code[4:8]}-{code[8:]}"
    
    coupon = Coupon.query.filter_by(code=code).first()
    
    if not coupon:
        flash('券码不存在', 'danger')
        return redirect(url_for('customer_index'))
    
    if not coupon.can_use():
        flash('该券码已被使用或已过期', 'danger')
        return redirect(url_for('customer_index'))
    
    existing = CustomerCoupon.query.filter_by(
        customer_id=current_user.id,
        coupon_id=coupon.id
    ).first()
    
    if existing:
        flash('您已经领取过这张券了', 'warning')
        return redirect(url_for('customer_my_coupons'))
    
    customer_coupon = CustomerCoupon(
        customer_id=current_user.id,
        coupon_id=coupon.id
    )
    db.session.add(customer_coupon)
    db.session.commit()
    
    flash('领取成功！', 'success')
    return redirect(url_for('customer_my_coupons'))


@app.route('/m/claim_public/<int:coupon_id>')
@login_required
@customer_required
def customer_claim_public(coupon_id):
    coupon = Coupon.query.get_or_404(coupon_id)
    
    if not coupon.is_public:
        flash('该券码不是公开活动', 'danger')
        return redirect(url_for('customer_index'))
    
    if not coupon.can_use():
        flash('该券码已被使用或已过期', 'danger')
        return redirect(url_for('customer_index'))
    
    existing = CustomerCoupon.query.filter_by(
        customer_id=current_user.id,
        coupon_id=coupon.id
    ).first()
    
    if existing:
        flash('您已经领取过这张券了', 'warning')
        return redirect(url_for('customer_my_coupons'))
    
    customer_coupon = CustomerCoupon(
        customer_id=current_user.id,
        coupon_id=coupon.id
    )
    db.session.add(customer_coupon)
    db.session.commit()
    
    flash('领取成功！', 'success')
    return redirect(url_for('customer_my_coupons'))


@app.route('/m/shops')
def customer_shops():
    shops = Shop.query.filter_by(is_active=True).all()
    return render_template('customer/shops.html', shops=shops)


@app.route('/m/coupons')
def customer_coupons():
    public_coupons = Coupon.query.filter_by(
        is_public=True, 
        status='active'
    ).filter(
        db.or_(Coupon.expires_at == None, Coupon.expires_at > datetime.utcnow())
    ).order_by(Coupon.created_at.desc()).all()
    
    return render_template('customer/coupons.html', coupons=public_coupons)


@app.route('/m/profile')
def customer_profile():
    if not current_user.is_authenticated or not isinstance(current_user, Customer):
        return redirect(url_for('customer_login'))
    
    total_claimed = CustomerCoupon.query.filter_by(customer_id=current_user.id).count()
    used_count = CustomerCoupon.query.filter_by(
        customer_id=current_user.id, 
        status=CustomerCoupon.STATUS_USED
    ).count()
    
    return render_template('customer/profile.html',
                         total_claimed=total_claimed,
                         used_count=used_count)


def init_db():
    with app.app_context():
        db.create_all()
        if Shop.query.count() == 0:
            demo_shops = [
                {'name': '奶茶店A', 'username': 'milktea_a', 'password': '123456', 'contact': '张老板 13800138001', 'phone': '13800138001', 'address': '学校东门左侧100米', 'description': '新鲜现做，珍珠奶茶、果茶、咖啡应有尽有', 'business_hours': '10:00-22:00'},
                {'name': '汉堡店B', 'username': 'burger_b', 'password': '123456', 'contact': '李老板 13800138002', 'phone': '13800138002', 'address': '学校西门右侧50米', 'description': '美式汉堡、炸鸡、薯条，现点现做', 'business_hours': '09:00-21:00'},
                {'name': '水果店C', 'username': 'fruit_c', 'password': '123456', 'contact': '王老板 13800138003', 'phone': '13800138003', 'address': '学校北门旁', 'description': '每日新鲜水果，价格实惠', 'business_hours': '08:00-20:00'},
            ]
            for s in demo_shops:
                shop = Shop(
                    name=s['name'], 
                    username=s['username'], 
                    contact=s['contact'],
                    phone=s['phone'],
                    address=s['address'],
                    description=s['description'],
                    business_hours=s['business_hours']
                )
                shop.set_password(s['password'])
                db.session.add(shop)
            db.session.commit()
            print('数据库初始化完成，已创建3个演示店铺')
        
        if Customer.query.count() == 0:
            demo_customers = [
                {'phone': '13900139001', 'nickname': '小明', 'password': '123456'},
                {'phone': '13900139002', 'nickname': '小红', 'password': '123456'},
            ]
            for c in demo_customers:
                customer = Customer(phone=c['phone'], nickname=c['nickname'])
                customer.set_password(c['password'])
                db.session.add(customer)
            db.session.commit()
            print('已创建2个演示顾客账号')


if __name__ == '__main__':
    init_db()
    app.run(debug=True, port=5000)
