import json
import unittest
from app import app
from database import init_db

class VastvTestCase(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        self.client = app.test_client()

    def test_01_index_page(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Vastv', response.data)
        self.assertIn(b'Movie Arena', response.data)

    def test_02_categories_discover(self):
        categories = ['Trending', 'K-drama', 'Bollywood', 'Hollywood', 'Anime', 'Asian Cinema', 'Web Series']
        for cat in categories:
            res = self.client.get(f'/api/media/discover?category={cat}')
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertGreater(data['count'], 0, f"Category {cat} should have items")
            first = data['results'][0]
            self.assertTrue(first['poster'].startswith('http'), f"Poster should be live URL for {first['title']}")
            self.assertIn('blended_rating', first)
            print(f"[OK] Category '{cat}' loaded {data['count']} items (sample: {first['title']}, rating: {first['blended_rating']})")

    def test_03_search_api(self):
        res = self.client.get('/api/media/search?q=Inception')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertGreater(data['count'], 0)
        print(f"[OK] Search for 'Inception' returned {data['count']} matches")

    def test_04_reviews_lifecycle(self):
        media_id = "tt1375666"
        res = self.client.post('/api/reviews', json={
            "media_id": media_id,
            "user_name": "Test Critic",
            "rating": 5,
            "headline": "Absolute Cinema",
            "review_text": "Christopher Nolan's pinnacle mind-bending work."
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['success'])
        
        det_res = self.client.get(f'/api/media/detail/{media_id}')
        self.assertEqual(det_res.status_code, 200)
        det_data = det_res.get_json()
        self.assertGreaterEqual(det_data['review_stats']['count'], 1)
        print(f"[OK] Review submitted and verified in detail for {det_data['title']}")

    def test_05_movie_arena_comparison(self):
        res = self.client.post('/api/media/compare', json={
            "ids": ["tt1375666", "tt0468569", "tt10919420"]
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data['count'], 3)
        for item in data['items']:
            self.assertIn('api_rating', item)
            self.assertIn('community_rating', item)
            self.assertIn('blended_rating', item)
        print(f"[OK] Movie Arena comparison verified for {data['count']} titles")

    def test_06_two_step_auth_flow(self):
        import time
        test_email = f"jordan_{int(time.time())}@vastav.edu"
        reg_res = self.client.post('/api/auth/register', json={

            "name": "Jordan Doe",
            "email": test_email,
            "password": "SecretPassword123"
        })
        self.assertEqual(reg_res.status_code, 200)
        reg_data = reg_res.get_json()
        self.assertEqual(reg_data['status'], 'otp_required')
        otp = reg_data['simulated_code']
        self.assertTrue(len(otp) == 6)

        otp_res = self.client.post('/api/auth/verify-otp', json={
            "email": test_email,
            "code": otp,
            "purpose": "register"
        })
        self.assertEqual(otp_res.status_code, 200)
        otp_data = otp_res.get_json()
        self.assertEqual(otp_data['status'], 'authenticated')
        print("[OK] Registration + OTP 2-step verification passed")

        login1_res = self.client.post('/api/auth/login-step1', json={
            "email": test_email,
            "password": "SecretPassword123"
        })
        self.assertEqual(login1_res.status_code, 200)
        login1_data = login1_res.get_json()
        self.assertEqual(login1_data['status'], 'otp_required')
        login_otp = login1_data['simulated_code']

        login2_res = self.client.post('/api/auth/verify-otp', json={
            "email": test_email,
            "code": login_otp,
            "purpose": "login"
        })
        self.assertEqual(login2_res.status_code, 200)
        login2_data = login2_res.get_json()
        self.assertEqual(login2_data['status'], 'authenticated')
        print("[OK] Login Step 1 + Step 2 2FA verification passed")

        forgot_res = self.client.post('/api/auth/forgot-password', json={
            "email": test_email
        })
        self.assertEqual(forgot_res.status_code, 200)
        forgot_otp = forgot_res.get_json()['simulated_code']

        reset_res = self.client.post('/api/auth/reset-password', json={
            "email": test_email,
            "code": forgot_otp,
            "new_password": "NewSecretPassword456"
        })
        self.assertEqual(reset_res.status_code, 200)
        print("[OK] Forgot Password OTP + Password reset passed")

class BrowseTestCase(unittest.TestCase):

    def setUp(self):
        app.config['TESTING'] = True
        self.client = app.test_client()

    def browse(self, query):
        res = self.client.get('/api/media/browse?' + query)
        self.assertEqual(res.status_code, 200)
        return res.get_json()

    def test_options(self):
        data = self.client.get('/api/media/options').get_json()
        for key in ('genres', 'languages', 'regions', 'moods', 'type_counts'):
            self.assertIn(key, data)
        self.assertGreater(data['type_counts']['movie'], 0)

    def test_filters_combine(self):
        data = self.browse('types=series&regions=K-Drama&rating_min=7&sort=title:asc')
        titles = [i['title'] for i in data['results']]
        self.assertTrue(titles and titles == sorted(titles, key=str.lower))
        self.assertTrue(all(i['type'] == 'series' for i in data['results']))

    def test_year_runtime_genre(self):
        data = self.browse('genres=Drama,Thriller&year_from=2015&runtime_max=70&sort=rating:desc')
        self.assertTrue(data['results'])
        for item in data['results']:
            self.assertGreaterEqual(int(item['year'][:4]), 2015)
            self.assertLessEqual(item['runtime'], 70)

    def test_moods(self):
        opts = self.client.get('/api/media/options').get_json()['moods']
        for mood in ('Emotional', 'Scary', 'Mysterious', 'Epic', 'Family-friendly'):
            self.assertIn(mood, opts)
        for dup in ('Romantic', 'Funny'):
            self.assertNotIn(dup, opts)
        self.assertEqual(len(opts), len(set(opts)))
        data = self.browse('moods=Emotional')
        self.assertTrue(data['results'])
        self.assertTrue(all({'drama', 'romance'} & set(g.strip().lower() for g in i['genre'].split(',')) for i in data['results']))
        titles = {i['title'] for i in self.browse('moods=Scary')['results']}
        self.assertIn('Train to Busan', titles)

    def test_multi_key_sort(self):
        data = self.browse('regions=Anime&sort=year:desc,title:asc')
        years = [int(i['year'][:4]) for i in data['results']]
        self.assertEqual(years, sorted(years, reverse=True))

    def test_live_pages_keep_coming(self):
        from unittest.mock import patch

        def fake_tmdb(path, timeout=4.0, **params):
            page = params['page']
            return {"total_pages": 6, "results": [
                {"id": page * 100 + n, "title": f"Live {page}-{n}", "release_date": "2021-05-05",
                 "poster_path": "/p.jpg", "genre_ids": [18], "vote_average": 7.2, "original_language": "en"}
                for n in range(20)]}

        with patch('services.browse._tmdb', fake_tmdb):
            first = self.browse('types=movie&genres=Drama&page=1')
            later = self.browse('types=movie&genres=Drama&page=2')
            last = self.browse('types=movie&genres=Drama&page=3')
        self.assertGreaterEqual(first['count'], 40)
        self.assertTrue(first['has_more'] and later['has_more'])
        self.assertFalse(last['has_more'])
        self.assertTrue(later['count'] >= 40)

    def test_bad_input_is_ignored(self):
        data = self.browse('rating_min=abc&genres=NotAGenre&sort=nonsense:up&page=zzz')
        self.assertIn('results', data)

if __name__ == '__main__':
    unittest.main()
