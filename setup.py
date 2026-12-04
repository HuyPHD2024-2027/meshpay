#!/usr/bin/env python

"Setuptools params"

from setuptools import setup, find_packages
from os.path import join

# Get version number from source tree
import sys
sys.path.append( '.' )
import ast
from pathlib import Path
version_tree = ast.parse((Path(__file__).resolve().parent / 'mn_wifi/net.py').read_text())
VERSION = next(ast.literal_eval(n.value) for n in version_tree.body
               if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'VERSION' for t in n.targets))

scripts = [ join( 'bin', filename ) for filename in [ 'mn' ] ]

modname = distname = 'mininet-wifi'

setup(
    name=distname,
    version=VERSION,
    description='Process-based SDN emulator',
    author='Bob Lantz; and Ramon Fontes',
    author_email='rlantz@cs.stanford.edu; ramon.fontes@ufrn.br',
    packages=['mn_wifi', 'mn_wifi.sixLoWPAN', 'mn_wifi.wwan', 'mn_wifi.btvirt', 'mn_wifi.data', 'mn_wifi.examples',
              'mn_wifi.examples.eap-tls', 'mn_wifi.examples.eap-tls.CA', 'mn_wifi.examples.p4',
              'mn_wifi.sumo', 'mn_wifi.sumo.sumolib', 'mn_wifi.sumo.traci',
              'mn_wifi.sumo.data', 'mn_wifi.sumo.sumolib.net', 'mn_wifi.sumo.sumolib.output',
              'mn_wifi.sumo.sumolib.shapes', 'util', 
              'mn_wifi.services', 'mn_wifi.services.abis', 'mn_wifi.services.core',
              ] + find_packages(include=['meshpay', 'meshpay.*']),
    entry_points={'console_scripts': ['meshpay=meshpay.__main__:main']},
    package_data={'meshpay.network.wifi6': ['native/*.h', 'native/*.inc', 'native/patches/*.patch'],
                  'util' : ['m'], 'mn_wifi.sumo.data': ['*.xml', '*.sumocfg'],
                  'mn_wifi.data': ['signal_table_ieee80211ax',
                                   'signal_table_ieee80211n_gi20',
                                   'signal_table_ieee80211n_gi40',
                                   'signal_table_ieee80211n_sgi20',
                                   'signal_table_ieee80211n_sgi40'],
                  'mn_wifi.examples.eap-tls': ['eap_users'],
                  'mn_wifi.examples.eap-tls.CA': ['*.sh'],
                  'mn_wifi.examples.p4': ['*.json'],
                  'mn_wifi.services.abis': ['*.json']},
    long_description="""
        Mininet-WiFi is a network emulator which uses lightweight
        virtualization to create virtual networks for rapid
        prototyping of Software-Defined Wireless Network (SDWN) designs
        using OpenFlow.
        """,
    classifiers=[
          "License :: OSI Approved :: BSD License",
          "Programming Language :: Python",
          "Development Status :: 5 - Production/Stable",
          "Intended Audience :: Developers",
          "Topic :: System :: Emulators",
    ],
    keywords='networking emulator protocol Internet OpenFlow SDN',
    license='BSD',
    install_requires=[
        'setuptools',
        'matplotlib',
        'web3>=6.15.1',
        'eth-account==0.9.0',
        'eth-utils>=2.3.1',
        'python-dotenv>=1.0.0',
        'pydantic>=2.5.0',
        'flwr>=1.0.0',
        'numpy',
        'cnsplots>=0.5.0',
    ],
    data_files=[('/usr/local/bin', ['bin/mn'])]
)
