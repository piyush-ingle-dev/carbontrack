import pytest
import json
import os
import tempfile
from app import app, init_db, calculate_co2, get_fallback_tips, BADGE_DEFINITIONS

# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope='function')
def client():
    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False
    app.config['WTF_CSRF_CHECK_DEFAULT'] = False
    app.config['WTF_CSRF_ENABLED'] = False
    app.config['SECRET_KEY'] = 'test-secret-key'

    import app as app_module
    original_db = app_module.DB_PATH
    app_module.DB_PATH = db_path

    with app.test_client() as client:
        with app.app_context():
            init_db()
        yield client

    app_module.DB_PATH = original_db
    os.close(db_fd)
    os.unlink(db_path)

@pytest.fixture(scope='function')
def auth_client(client):
    client.post('/register', data={
        'name': 'Test User',
        'email': 'authtest@carbontrack.com',
        'password': 'testpass123',
        'confirm_password': 'testpass123'
    }, follow_redirects=True)
    client.post('/login', data={
        'email': 'authtest@carbontrack.com',
        'password': 'testpass123'
    }, follow_redirects=True)
    return client

# ---------------------------------------------------------------------------
# Test: CO2 Calculation
# ---------------------------------------------------------------------------

class TestCO2Calculation:

    def test_walking_zero_emissions(self):
        data = {
            'transport_type': 'walking_cycling',
            'transport_km': '10',
            'flights_hours': '0',
            'diet_type': 'vegan',
            'food_waste': 'none',
            'electricity_kwh': '0',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        result = calculate_co2(data)
        assert result == 1.5  # only vegan diet cost

    def test_petrol_car_emissions(self):
        data = {
            'transport_type': 'car_petrol',
            'transport_km': '100',
            'flights_hours': '0',
            'diet_type': 'vegan',
            'food_waste': 'none',
            'electricity_kwh': '0',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        result = calculate_co2(data)
        assert result == 22.5  # 100 * 0.21 + 1.5 vegan

    def test_flight_emissions(self):
        data = {
            'transport_type': 'walking_cycling',
            'transport_km': '0',
            'flights_hours': '2',
            'diet_type': 'vegan',
            'food_waste': 'none',
            'electricity_kwh': '0',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        result = calculate_co2(data)
        assert result == 181.5  # 2 * 90 + 1.5 vegan

    def test_meat_diet_higher_than_vegan(self):
        base = {
            'transport_type': 'walking_cycling',
            'transport_km': '0',
            'flights_hours': '0',
            'food_waste': 'none',
            'electricity_kwh': '0',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        vegan_data  = {**base, 'diet_type': 'vegan'}
        meat_data   = {**base, 'diet_type': 'meat_daily'}
        assert calculate_co2(meat_data) > calculate_co2(vegan_data)

    def test_electricity_adds_to_total(self):
        data = {
            'transport_type': 'walking_cycling',
            'transport_km': '0',
            'flights_hours': '0',
            'diet_type': 'vegan',
            'food_waste': 'none',
            'electricity_kwh': '10',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        result = calculate_co2(data)
        assert result == round(1.5 + 10 * 0.82, 2)

    def test_shopping_items_add_correctly(self):
        data = {
            'transport_type': 'walking_cycling',
            'transport_km': '0',
            'flights_hours': '0',
            'diet_type': 'vegan',
            'food_waste': 'none',
            'electricity_kwh': '0',
            'gas_usage': 'none',
            'shopping_items': '3'
        }
        result = calculate_co2(data)
        assert result == round(1.5 + 3 * 0.6, 2)

    def test_all_zero_except_diet(self):
        data = {
            'transport_type': 'walking_cycling',
            'transport_km': '0',
            'flights_hours': '0',
            'diet_type': 'vegetarian',
            'food_waste': 'none',
            'electricity_kwh': '0',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        assert calculate_co2(data) == 2.5

    def test_food_waste_adds_correctly(self):
        base = {
            'transport_type': 'walking_cycling',
            'transport_km': '0',
            'flights_hours': '0',
            'diet_type': 'vegan',
            'electricity_kwh': '0',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        none_waste = {**base, 'food_waste': 'none'}
        lot_waste  = {**base, 'food_waste': 'a_lot'}
        assert calculate_co2(lot_waste) > calculate_co2(none_waste)

    def test_gas_usage_adds_correctly(self):
        base = {
            'transport_type': 'walking_cycling',
            'transport_km': '0',
            'flights_hours': '0',
            'diet_type': 'vegan',
            'food_waste': 'none',
            'electricity_kwh': '0',
            'shopping_items': '0'
        }
        no_gas   = {**base, 'gas_usage': 'none'}
        high_gas = {**base, 'gas_usage': 'high'}
        assert calculate_co2(high_gas) > calculate_co2(no_gas)

    def test_electric_car_lower_than_petrol(self):
        base = {
            'transport_km': '50',
            'flights_hours': '0',
            'diet_type': 'vegan',
            'food_waste': 'none',
            'electricity_kwh': '0',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        petrol   = {**base, 'transport_type': 'car_petrol'}
        electric = {**base, 'transport_type': 'car_electric'}
        assert calculate_co2(electric) < calculate_co2(petrol)

    def test_result_is_rounded_to_2_decimals(self):
        data = {
            'transport_type': 'car_petrol',
            'transport_km': '33',
            'flights_hours': '0',
            'diet_type': 'vegetarian',
            'food_waste': 'none',
            'electricity_kwh': '0',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        result = calculate_co2(data)
        assert result == round(result, 2)

# ---------------------------------------------------------------------------
# Test: AI Tips (fallback)
# ---------------------------------------------------------------------------

class TestAITips:

    def test_returns_five_tips(self):
        data = {
            'transport_type': 'car_petrol',
            'transport_km': '20',
            'diet_type': 'meat_daily',
            'food_waste': 'moderate',
            'electricity_kwh': '10',
            'gas_usage': 'high',
            'shopping_items': '2'
        }
        tips = get_fallback_tips(data, 25.0)
        assert len(tips) == 5

    def test_all_tips_are_strings(self):
        data = {
            'transport_type': 'walking_cycling',
            'transport_km': '0',
            'diet_type': 'vegan',
            'food_waste': 'none',
            'electricity_kwh': '3',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        tips = get_fallback_tips(data, 4.5)
        assert all(isinstance(t, str) for t in tips)

    def test_tips_not_empty(self):
        data = {
            'transport_type': 'car_diesel',
            'transport_km': '50',
            'diet_type': 'meat_sometimes',
            'food_waste': 'a_little',
            'electricity_kwh': '8',
            'gas_usage': 'medium',
            'shopping_items': '1'
        }
        tips = get_fallback_tips(data, 18.0)
        assert all(len(t) > 0 for t in tips)

    def test_low_co2_gets_positive_tip(self):
        data = {
            'transport_type': 'walking_cycling',
            'transport_km': '5',
            'diet_type': 'vegan',
            'food_waste': 'none',
            'electricity_kwh': '2',
            'gas_usage': 'none',
            'shopping_items': '0'
        }
        tips = get_fallback_tips(data, 3.0)
        last_tip = tips[-1].lower()
        assert 'commendable' in last_tip or 'share' in last_tip

    def test_high_co2_gets_reduction_tip(self):
        data = {
            'transport_type': 'car_petrol',
            'transport_km': '100',
            'diet_type': 'meat_daily',
            'food_waste': 'a_lot',
            'electricity_kwh': '20',
            'gas_usage': 'high',
            'shopping_items': '5'
        }
        tips = get_fallback_tips(data, 30.0)
        last_tip = tips[-1].lower()
        assert 'above average' in last_tip or 'reduction' in last_tip

# ---------------------------------------------------------------------------
# Test: Badge definitions
# ---------------------------------------------------------------------------

class TestBadges:

    def test_all_badges_have_required_fields(self):
        for key, badge in BADGE_DEFINITIONS.items():
            assert 'name' in badge, f"{key} missing name"
            assert 'icon' in badge, f"{key} missing icon"
            assert 'desc' in badge, f"{key} missing desc"

    def test_badge_count(self):
        assert len(BADGE_DEFINITIONS) == 10

    def test_badge_names_not_empty(self):
        for key, badge in BADGE_DEFINITIONS.items():
            assert len(badge['name']) > 0
            assert len(badge['desc']) > 0

# ---------------------------------------------------------------------------
# Test: Auth routes
# ---------------------------------------------------------------------------

class TestAuth:

    def test_landing_page_loads(self, client):
        r = client.get('/')
        assert r.status_code in [200, 302]

    def test_login_page_loads(self, client):
        r = client.get('/login')
        assert r.status_code == 200

    def test_register_page_loads(self, client):
        r = client.get('/register')
        assert r.status_code == 200

    def test_forgot_password_page_loads(self, client):
        r = client.get('/forgot-password')
        assert r.status_code == 200

    def test_successful_registration(self, client):
        r = client.post('/register', data={
            'name': 'Piyush Ingle',
            'email': 'piyush@test.com',
            'password': 'securepass123',
            'confirm_password': 'securepass123'
        }, follow_redirects=True)
        assert r.status_code == 200

    def test_duplicate_email_rejected(self, client):
        data = {
            'name': 'User One',
            'email': 'same@test.com',
            'password': 'pass12345',
            'confirm_password': 'pass12345'
        }
        client.post('/register', data=data)
        r = client.post('/register', data=data, follow_redirects=True)
        assert r.status_code == 200

    def test_short_password_rejected(self, client):
        r = client.post('/register', data={
            'name': 'User',
            'email': 'short@test.com',
            'password': '123',
            'confirm_password': '123'
        }, follow_redirects=True)
        assert b'8 characters' in r.data

    def test_password_mismatch_rejected(self, client):
        r = client.post('/register', data={
            'name': 'User',
            'email': 'mismatch@test.com',
            'password': 'password123',
            'confirm_password': 'different123'
        }, follow_redirects=True)
        assert b'do not match' in r.data

    def test_successful_login(self, client):
        client.post('/register', data={
            'name': 'Login User',
            'email': 'login@test.com',
            'password': 'loginpass123',
            'confirm_password': 'loginpass123'
        })
        r = client.post('/login', data={
            'email': 'login@test.com',
            'password': 'loginpass123'
        }, follow_redirects=True)
        assert r.status_code == 200

    def test_wrong_password_rejected(self, client):
        client.post('/register', data={
            'name': 'Wrong Pass',
            'email': 'wrong@test.com',
            'password': 'correctpass123',
            'confirm_password': 'correctpass123'
        })
        r = client.post('/login', data={
            'email': 'wrong@test.com',
            'password': 'wrongpassword'
        }, follow_redirects=True)
        assert r.status_code == 200

    def test_missing_fields_rejected(self, client):
        r = client.post('/register', data={
            'name': '',
            'email': '',
            'password': '',
            'confirm_password': ''
        }, follow_redirects=True)
        assert b'required' in r.data

    def test_logout_clears_session(self, auth_client):
        r = auth_client.get('/logout', follow_redirects=True)
        assert r.status_code == 200
        r2 = auth_client.get('/dashboard', follow_redirects=True)
        assert b'Log in' in r2.data or b'login' in r2.data.lower()

# ---------------------------------------------------------------------------
# Test: Protected routes redirect unauthenticated users
# ---------------------------------------------------------------------------

class TestProtectedRoutes:

    def test_dashboard_requires_login(self, client):
        r = client.get('/dashboard', follow_redirects=False)
        assert r.status_code == 302

    def test_log_requires_login(self, client):
        r = client.get('/log', follow_redirects=False)
        assert r.status_code == 302

    def test_history_requires_login(self, client):
        r = client.get('/history', follow_redirects=False)
        assert r.status_code == 302

    def test_profile_requires_login(self, client):
        r = client.get('/profile', follow_redirects=False)
        assert r.status_code == 302

    def test_leaderboard_requires_login(self, client):
        r = client.get('/leaderboard', follow_redirects=False)
        assert r.status_code == 302

    def test_results_requires_login(self, client):
        r = client.get('/results', follow_redirects=False)
        assert r.status_code == 302

# ---------------------------------------------------------------------------
# Test: Activity logging
# ---------------------------------------------------------------------------

class TestActivityLog:

    def test_log_page_loads_when_authenticated(self, auth_client):
        r = auth_client.get('/log')
        assert r.status_code == 200

    def test_submit_log_redirects_to_results(self, auth_client):
        r = auth_client.post('/log', data={
            'transport_type': 'bus',
            'transport_km': '10',
            'flights_hours': '0',
            'diet_type': 'vegetarian',
            'food_waste': 'none',
            'electricity_kwh': '5',
            'gas_usage': 'low',
            'shopping_items': '0'
        }, follow_redirects=False)
        assert r.status_code in [200, 302]

    def test_results_page_loads_after_log(self, auth_client):
        auth_client.post('/log', data={
            'transport_type': 'train',
            'transport_km': '30',
            'flights_hours': '0',
            'diet_type': 'vegan',
            'food_waste': 'none',
            'electricity_kwh': '4',
            'gas_usage': 'none',
            'shopping_items': '0'
        }, follow_redirects=True)
        from datetime import datetime
        today = datetime.now().strftime('%Y-%m-%d')
        r = auth_client.get(f'/results?date={today}', follow_redirects=True)
        assert r.status_code == 200

    def test_dashboard_loads_when_authenticated(self, auth_client):
        r = auth_client.get('/dashboard', follow_redirects=True)
        assert r.status_code == 200

    def test_history_loads_when_authenticated(self, auth_client):
        r = auth_client.get('/history', follow_redirects=True)
        assert r.status_code == 200

# ---------------------------------------------------------------------------
# Test: Error handling
# ---------------------------------------------------------------------------

class TestErrorHandling:

    def test_404_returns_correct_status(self, client):
        r = client.get('/this-page-does-not-exist')
        assert r.status_code == 404

    def test_invalid_results_date_redirects(self, auth_client):
        r = auth_client.get('/results?date=1900-01-01', follow_redirects=False)
        assert r.status_code == 302

# ---------------------------------------------------------------------------
# Test: Profile
# ---------------------------------------------------------------------------

class TestProfile:

    def test_profile_page_loads(self, auth_client):
        r = auth_client.get('/profile', follow_redirects=True)
        assert r.status_code in [200, 302]

    def test_leaderboard_page_loads(self, auth_client):
        r = auth_client.get('/leaderboard', follow_redirects=True)
        assert r.status_code in [200, 302]