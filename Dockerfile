FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY opportunity_miner.py /app/opportunity_miner.py
COPY rapid_agent_submission /app/rapid_agent_submission

EXPOSE 8080
CMD ["python", "rapid_agent_submission/opportunity_scout_agent.py", "serve", "--host", "0.0.0.0", "--port", "8080"]
