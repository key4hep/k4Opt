from k4opt.measurement import Collection, Events, Measurement, Metric, Setting


class Photons(Measurement):
    hits = Collection("SimCalorimeterHit")
    events = Events("simulation", hits)
    threshold: float = Setting()
    fired_cells = Metric("1")

    def measure(self):
        raise NotImplementedError
