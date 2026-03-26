import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from config import get_config, get_taxonomy

cfg = get_config()
tax = get_taxonomy()

print('配置加载成功')
print('  vision_model:', cfg['ollama']['vision_model'])
print('  text_model:', cfg['ollama']['text_model'])
print('  分类顶级数:', len(tax['categories']))

from core.scanner import FileScanner
from core.extractor import ContentExtractor
from models.ollama_client import OllamaClient
from models.classifier import DocumentClassifier

print('所有模块导入成功')

client = OllamaClient()
if client.is_available():
    models = client.list_models()
    print('Ollama在线，已安装模型:', models)
else:
    print('Ollama未启动（请运行 ollama serve）')
