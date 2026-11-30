# Official Apify Python + Playwright image (Chromium & Xvfb pre-installed)
FROM apify/actor-python-playwright:3.12

USER myuser

COPY --chown=myuser:myuser requirements.txt ./

RUN echo "Python version:" \
 && python --version \
 && pip install --no-cache-dir -r requirements.txt

COPY --chown=myuser:myuser . ./

RUN python -m compileall -q src/

CMD ["python", "-m", "src"]
