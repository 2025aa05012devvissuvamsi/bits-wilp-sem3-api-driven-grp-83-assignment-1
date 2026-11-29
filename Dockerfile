FROM public.ecr.aws/lambda/python:3.13

ENV MPLCONFIGDIR=/tmp/matplotlib

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/pipeline ${LAMBDA_TASK_ROOT}/pipeline

CMD ["pipeline.handlers.ingest_handler"]
