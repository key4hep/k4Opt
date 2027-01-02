from k4opt.evaluation import Evaluator, Events


class Photons(Evaluator):
    events = Events("simulation", hits="SimCalorimeterHit")
    threshold: float
    metrics = {"ecal_barrel.angular_residual": "mrad", "ecal_barrel.fired_cells": "1"}

    def evaluate(self):
        raise NotImplementedError
