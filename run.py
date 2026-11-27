from fraud_alert import create_app, db


app = create_app()


if __name__ == "__main__":
    if app.config["APP_ENV"] == "production":
        raise RuntimeError("Use a production WSGI server with wsgi:app")
    with app.app_context():
        db.create_all()
    app.run(host="127.0.0.1", port=5000, debug=False)
