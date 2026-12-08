import pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'backend'))
from local_models import model_load_error
class RuntimeErrorTests(unittest.TestCase):
 def test_actual_qwen4_failure_has_precise_remedy(self):
  log="error loading model vocabulary: unknown pre-tokenizer type: 'qwen4'\nfailed to load model /model.gguf"
  result=model_load_error(log)
  self.assertIn('предтокенизатор «qwen4»',result)
  self.assertNotIn('памят',result)
  self.assertIn('Смена квантования не устраняет',result)
 def test_generic_load_failure_does_not_invent_oom(self):
  result=model_load_error('failed to load model: missing tensor blk.0.attn_q.weight')
  self.assertNotIn('памят',result)
  self.assertIn('missing tensor',result)
 def test_actual_allocation_error_is_identified(self):
  self.assertIn('выделить память',model_load_error('ggml_backend_metal_buffer_type_alloc_buffer: failed to allocate buffer'))
 def test_unknown_architecture_is_specific(self):
  self.assertIn('архитектуру «future-model»',model_load_error("unknown model architecture: 'future-model'"))
