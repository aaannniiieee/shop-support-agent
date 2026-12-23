import asyncio
import json
import os
import time

from openai import AsyncOpenAI, DefaultAsyncHttpxClient
from pydantic_ai import Agent, Tool, UsageLimitExceeded, UsageLimits
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.vllm import VLLMProvider

from agent import (FUNCTIONS, MAX_STEPS, MAX_TOKENS, SYSTEM, TOOLS, execute, find_buyer, refuse, save_trace,
                   stop_answer)
from llm import load_env

os.environ.setdefault('PYDANTIC_AI_NO_BANNER', '1')
os.environ.setdefault('PYDANTIC_AI_NO_VERSION_CHECK', '1')

SETTINGS = {'extra_body': {'chat_template_kwargs': {'enable_thinking': False}}}


def total(trace, field):
    result = 0
    for event in trace:
        if event['type'] == 'model':
            result += event[field]
    return result


def make_client(trace):
    async def on_request(request):
        request.extensions['start'] = time.time()

    async def on_response(response):
        if response.status_code != 200:
            return
        body = json.loads(await response.aread())
        message = body['choices'][0]['message']
        trace.append({
            'step': total(trace, 'count') + 1,
            'type': 'model',
            'count': 1,
            'text': message['content'],
            'calls': len(message.get('tool_calls') or []),
            'tokens': body['usage']['total_tokens'],
            'seconds': round(time.time() - response.request.extensions['start'], 2),
        })

    http = DefaultAsyncHttpxClient(event_hooks={'request': [on_request], 'response': [on_response]})
    return AsyncOpenAI(base_url=os.environ['LLM_BASE_URL'], api_key=os.environ['LLM_API_KEY'],
                       http_client=http, max_retries=15, timeout=60)


def make_tools(db, functions, buyer, confirm, trace):
    def make_tool(schema):
        name = schema['name']

        async def call(**args):
            arguments = json.dumps(args, ensure_ascii=False)
            result = execute(db, functions, buyer, name, arguments, confirm)
            trace.append({'step': total(trace, 'count'), 'type': 'tool', 'name': name, 'arguments': arguments,
                          'result': result})
            return json.dumps(result, ensure_ascii=False)

        return Tool.from_schema(call, name, schema['description'], schema['parameters'])

    tools = []
    for item in TOOLS:
        tools.append(make_tool(item['function']))
    return tools


async def run(question, history, tools, trace, limits):
    async with make_client(trace) as client:
        model = OpenAIChatModel(os.environ['LLM_MODEL'], provider=VLLMProvider(openai_client=client))
        agent = Agent(model, instructions=SYSTEM, tools=tools, model_settings=SETTINGS, retries=3)
        return await agent.run(question, message_history=history, usage_limits=limits)


def run_agent(db, messages, functions=FUNCTIONS, confirm=refuse, max_steps=MAX_STEPS, max_tokens=MAX_TOKENS):
    load_env()
    question = messages[-1]['content']
    buyer = find_buyer(db, messages)
    history = []
    for message in messages:
        if message['role'] == 'assistant':
            history = message['history']
    trace = []
    stopped = None
    tools = make_tools(db, functions, buyer, confirm, trace)
    limits = UsageLimits(request_limit=max_steps, total_tokens_limit=max_tokens)
    try:
        output = asyncio.run(run(question, history, tools, trace, limits))
        answer = output.output
        history = output.all_messages()
    except UsageLimitExceeded:
        stopped = 'max_tokens' if total(trace, 'tokens') > max_tokens else 'max_steps'
        answer = stop_answer(trace)
    messages.append({'role': 'assistant', 'content': answer, 'history': history})

    result = {
        'question': question,
        'buyer': buyer,
        'answer': answer,
        'stopped': stopped,
        'steps': total(trace, 'count'),
        'tokens': total(trace, 'tokens'),
        'seconds': round(total(trace, 'seconds'), 2),
        'trace': trace,
    }
    result['trace_file'] = save_trace(result).name
    return result
