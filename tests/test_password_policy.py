import unittest

import app


class PasswordPolicyTests(unittest.TestCase):
    def test_accepts_six_to_256_characters(self):
        self.assertEqual(app.password_field({'password': '121212'}), '121212')
        password = 'x' * 256
        self.assertEqual(app.password_field({'password': password}), password)

    def test_rejects_passwords_outside_the_allowed_length(self):
        for password in ('12345', 'x' * 257):
            with self.subTest(length=len(password)), self.assertRaises(app.APIError) as raised:
                app.password_field({'password': password})
            self.assertEqual(raised.exception.message, 'Password must be 6 to 256 characters')


if __name__ == '__main__':
    unittest.main()
