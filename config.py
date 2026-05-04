import os

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'coupon-sharing-secret-key-2024'
    SQLALCHEMY_DATABASE_URI = os.environ.get('DATABASE_URL') or 'sqlite:///coupons.db'
    SQLALCHEMY_TRACK_MODIFICATIONS = False
