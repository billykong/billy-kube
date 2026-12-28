# One backtest task (backtest.py). The data is mounted, not built in.
FROM python@sha256:3dd7cc108ec1493442514f5c2a871af6af0ec31d768ff6e378a93340c3b3db5f
COPY backtest.py /backtest.py
USER 65534
ENTRYPOINT ["python3", "-I", "/backtest.py"]
