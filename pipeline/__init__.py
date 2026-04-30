"""Generic content-agnostic podcast pipeline.

The core pipeline (transcript → voice-select → tts → mix → tag) consumes
generic transcript.json files and produces tagged MP3 episodes. Source-
specific work lives under pipeline.adapters.<name>.
"""
__version__ = "0.0.1"
