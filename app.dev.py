"""
Local development server entry point.
Run: python app.dev.py
"""
from app import create_app

app = create_app()

if __name__ == '__main__':
    print('Starting TraceIt - Field Sales Tracker (Dev)...')
    print('   Local URL: http://localhost:5000')
    print('   Admin:     admin / admin123')
    app.run(debug=True, host='0.0.0.0', port=5000)
